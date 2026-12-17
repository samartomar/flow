"""Choosing the speech engine live: `Session.set_engine`, and the profile that remembers it.

What is pinned, in the order a switch meets it:

  **It refuses while anything is using the transcriber**, with a reason — the microphone
  open, speech being gated, a decode queued or running, a reply playing — and nothing is
  built, swapped or unloaded when it does.

  **No decode is ever handed a transcriber that has been unloaded.** The new engine is
  loaded off the session's thread, the swap is made under the decode worker's own lock
  only if nothing is queued, and the old engine is unloaded *after* the worker points at
  the new one. If the person started talking while it loaded, the switch is abandoned and
  the engine just loaded is released.

  **The choice is remembered only once it has happened**, and a bad value in the profile
  is a named fault rather than a crash.
"""

import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flow import parakeet  # noqa: E402
from flow.profile import ENGINES, Profile  # noqa: E402
from flow.session import DecodeWorker, Session  # noqa: E402


class FakeMic:
    def __init__(self) -> None:
        self.level_db = -60.0

    def start(self) -> None: ...
    def stop(self) -> None: ...

    def drain(self):
        return []


class FakeEngine:
    """A transcriber that records what was done to it."""

    def __init__(self, engine: str, load_gate: threading.Event | None = None,
                 variant: str = "") -> None:
        self.engine = engine
        if variant:
            self.variant = variant
        self.loaded = False
        self.calls: list[str] = []
        self._gate = load_gate

    def load(self, final=None) -> None:
        if self._gate is not None:
            self._gate.wait(5)
        self.loaded = True
        self.calls.append("load")

    def warmup(self) -> None:
        self.calls.append("warmup")

    def unload(self) -> None:
        self.loaded = False
        self.calls.append("unload")

    def text(self, audio, *, final=False, hotwords="") -> str:
        if not self.loaded:
            raise AssertionError(f"{self.engine} decoded while unloaded")
        return self.engine


def reloaded(path) -> Profile:
    p = Profile(path)
    p.load()
    return p


def pump(session, until, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        session.pump_results()
        if until():
            return True
        time.sleep(0.01)
    return False


def notes(session):
    return [e.text for e in session._events if e.kind == "note"]


class _Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.profile = Profile(Path(self._tmp.name) / "profile.json")
        self.whisper = FakeEngine("whisper")
        self.whisper.loaded = True
        self.session = Session(asr=self.whisper, mic=FakeMic(), profile=self.profile)
        self.addCleanup(self.session.close)
        self.built: list[FakeEngine] = []
        self.gate: threading.Event | None = None

        def factory(name, variant=None):
            engine = FakeEngine(name, self.gate, variant or "")
            self.built.append(engine)
            return engine

        self.session.engine_factory = factory
        # Parakeet is installed and downloaded, unless a test says otherwise.
        for target, kwargs in (
                ("runtime_installed", {"return_value": (True, "")}),
                # Every build is downloaded except the GPU one, which needs a backend.
                ("model_present", {"side_effect": lambda key, model_dir=None: key != "gpu"}),
                ("gpu_backend", {"return_value": ("vulkan", "")})):
            patch = mock.patch.object(parakeet, target, **kwargs)
            patch.start()
            self.addCleanup(patch.stop)

    def switch(self, name="parakeet", variant=None):
        self.assertTrue(self.session.set_engine(name, variant))
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))


class TestSwitching(_Case):
    def test_whisper_tier_switch_keeps_working_models_when_cpu_fallback_is_missing(self):
        from flow.asr import WhisperTranscriber, default_models

        current = WhisperTranscriber("old-partial", "old-final", device="cuda")
        current._resolved = "cuda"
        current._models = {False: "working partial", True: "working final"}
        current._built = {False: "old-partial", True: "old-final"}
        self.session.asr = current
        self.assertTrue(self.session.worker.swap(current))
        self.profile.partial_model, self.profile.final_model = current.asked
        self.profile.save()
        model = mock.Mock(side_effect=[RuntimeError("GPU unavailable"),
                                       FileNotFoundError("CPU model missing")])
        with mock.patch.dict(sys.modules, {"faster_whisper": mock.Mock(WhisperModel=model)}):
            self.session.set_models(None, None, "cuda", installed_only=True)
            self.assertTrue(pump(self.session, lambda: any(
                "CPU model missing" in e.text for e in self.session._events)))
        self.assertEqual([(c.args[0], c.kwargs["device"], c.kwargs["local_files_only"])
                          for c in model.call_args_list],
                         [(default_models("cuda")[0], "cuda", True),
                          (default_models("cpu")[0], "cpu", True)])
        self.assertIs(self.session.worker._asr, current)
        self.assertEqual(current._models, {False: "working partial", True: "working final"})
        saved = reloaded(self.profile.path)
        self.assertEqual((saved.partial_model, saved.final_model), current.asked)

    def test_whisper_tier_switch_reuses_unchanged_tier_and_commits_after_load(self):
        from flow.asr import WhisperTranscriber

        current = WhisperTranscriber("base.en", "old-final", device="cpu")
        current._models = {False: "working partial", True: "working final"}
        current._built = {False: "base.en", True: "old-final"}
        self.session.asr = current
        self.assertTrue(self.session.worker.swap(current))
        model = mock.Mock()
        with mock.patch.dict(sys.modules, {"faster_whisper": mock.Mock(WhisperModel=model)}):
            self.session.set_models("base.en", "small.en", "cpu", installed_only=True)
            self.assertTrue(pump(self.session, lambda: self.session.asr is not current))
        model.assert_called_once()
        self.assertTrue(model.call_args.kwargs["local_files_only"])
        self.assertIs(self.session.asr, self.session.worker._asr)
        self.assertEqual(self.session.asr._models[False], "working partial")
        self.assertIs(self.session.asr._models[True], model.return_value)
        saved = reloaded(self.profile.path)
        self.assertEqual((saved.partial_model, saved.final_model), ("base.en", "small.en"))

    def test_missing_whisper_stays_offline_and_keeps_parakeet_running(self):
        from flow.asr import WhisperTranscriber

        current = FakeEngine("parakeet")
        self.session.asr = current
        candidate = WhisperTranscriber("small.en", "small.en", device="cpu")
        self.session.engine_factory = mock.Mock(return_value=candidate)
        with mock.patch("flow.home.models.complete", return_value=False), \
                mock.patch.object(candidate, "load") as load:
            self.assertTrue(self.session.set_engine("whisper"))
            self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
            load.assert_not_called()
        self.assertIs(self.session.asr, current)
        self.assertIn("Download small.en", self.session.engine_switch()["reason"])

    def test_it_loads_the_new_engine_swaps_it_in_and_unloads_the_old_one(self):
        self.switch()
        new = self.built[0]
        self.assertEqual(self.session.engine, "parakeet")
        self.assertIs(self.session.asr, new)
        self.assertIs(self.session.worker._asr, new)  # the decoder follows
        self.assertEqual(new.calls, ["load", "warmup"])
        self.assertEqual(self.whisper.calls[-1], "unload")
        self.assertIn("speech engine: parakeet (v2-int8)", notes(self.session))

    def test_the_choice_is_remembered_in_the_profile_once_it_has_happened(self):
        self.assertEqual(self.profile.engine, "")  # nobody has chosen yet
        self.switch()
        self.assertEqual(reloaded(self.profile.path).engine, "parakeet")

    def test_switching_back_reuses_the_engine_it_already_has(self):
        self.switch("parakeet")
        self.switch("whisper")
        self.assertIs(self.session.asr, self.whisper)
        self.assertEqual(len(self.built), 1)  # the factory was only needed once
        self.assertEqual(self.profile.engine, "whisper")

    def test_the_engine_in_use_is_a_no_op(self):
        self.assertTrue(self.session.set_engine("whisper"))
        self.assertEqual(self.built, [])

    def test_a_decode_after_the_switch_runs_on_the_new_engine(self):
        self.switch()
        self.session.worker.submit_final(np.zeros(1600, dtype=np.float32))
        self.assertTrue(pump(self.session, lambda: "parakeet" in self.session.draft.text))

    def test_an_engine_that_will_not_load_leaves_the_old_one_running(self):
        def boom(name, variant=None):
            engine = FakeEngine(name)
            engine.load = mock.Mock(side_effect=RuntimeError("no memory"))
            return engine

        self.session.engine_factory = boom
        self.assertTrue(self.session.set_engine("parakeet"))
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertIs(self.session.asr, self.whisper)
        self.assertTrue(self.whisper.loaded)
        self.assertEqual(self.profile.engine, "")  # a switch that failed is not a choice
        self.assertTrue(any("did not load" in n for n in notes(self.session)))

    def test_a_factory_that_raises_is_a_note_and_not_a_crash(self):
        self.session.engine_factory = mock.Mock(side_effect=RuntimeError("bad"))
        self.assertFalse(self.session.set_engine("parakeet"))
        self.assertIn("could not start", notes(self.session)[-1])
        self.assertFalse(self.session._switching_engine)


class TestManagedBuild(_Case):
    def setUp(self):
        super().setUp()
        from flow.home import Home

        self.session.home = Home(self.session, profile=self.profile)
        self.session.home.build_choices = ("int8",)
        self.profile.engine = "whisper"
        self.profile.final_model = "small"
        self.assertTrue(self.profile.save())

    def test_commit_only_after_loaded_and_the_utterance_finishes(self):
        self.gate = threading.Event()
        self.session.home.stage_build("int8")
        self.assertEqual(reloaded(self.profile.path).speech_build, "")
        self.assertIs(self.session.asr, self.whisper)
        self.session._utter = [np.zeros(1)]
        self.gate.set()
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertTrue(self.whisper.loaded)
        self.assertEqual(reloaded(self.profile.path).engine, "whisper")
        self.session._utter.clear()
        self.assertTrue(pump(self.session, lambda: self.session.engine_variant == "int8"))
        saved = reloaded(self.profile.path)
        self.assertEqual(saved.speech_build, "int8")
        self.assertEqual(saved.final_model, "small")

    def test_ready_build_waits_for_release_even_when_the_held_gate_is_quiet(self):
        self.gate = threading.Event()
        self.session.home.stage_build("int8")
        self.session._holding = True
        self.gate.set()
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertIs(self.session.asr, self.whisper)
        self.assertEqual(reloaded(self.profile.path).speech_build, "")
        self.session._holding = False
        self.assertTrue(pump(self.session, lambda: self.session.engine_variant == "int8"))
        self.assertEqual(reloaded(self.profile.path).speech_build, "int8")

    def test_cancel_while_loading_keeps_the_previous_recognizer_and_preference(self):
        self.gate = threading.Event()
        self.session.home.stage_build("int8")
        self.session.home.cancel_build()
        self.gate.set()
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertIs(self.session.asr, self.whisper)
        self.assertTrue(self.whisper.loaded)
        self.assertFalse(self.built[0].loaded)
        self.assertEqual(reloaded(self.profile.path).speech_build, "")

    def test_failed_load_can_be_retried_from_the_cache(self):
        def fail(*_):
            raise RuntimeError("could not load the weights")

        with mock.patch.object(FakeEngine, "load", fail):
            self.session.home.stage_build("int8")
            self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
            self.assertEqual(self.session.engine_switch()["state"], "failed")
            self.assertIs(self.session.asr, self.whisper)
            self.assertEqual(reloaded(self.profile.path).speech_build, "")
        with mock.patch.object(parakeet, "fetch") as fetch:
            self.session.home.stage_build("int8")
            self.assertTrue(pump(self.session, lambda: self.session.engine_variant == "int8"))
            self.assertTrue(fetch.call_args.kwargs["repair"])
        self.assertEqual(reloaded(self.profile.path).speech_build, "int8")

    def test_a_gpu_start_failure_can_recover_on_cpu_without_a_working_engine(self):
        gpu = FakeEngine("parakeet", variant="gpu")
        self.assertTrue(self.session.worker.swap(gpu))
        self.session.asr = gpu
        self.session.home.build_choices = ("gpu",)
        self.session.home.default_build = "gpu"
        with mock.patch.object(parakeet, "qualified_builds", return_value=("int8", "fp32", "v2-int8")), \
                mock.patch.object(gpu, "load", side_effect=parakeet.GpuStartFailed("bad device")), \
                mock.patch.object(parakeet, "model_present", return_value=True):
            self.session.home.stage_build("gpu")
            self.assertTrue(pump(self.session, lambda: self.session.engine_variant == "int8"))
        self.assertEqual(self.session.home.build_choices, ("v2-int8", "int8"))
        self.assertEqual(reloaded(self.profile.path).speech_build, "int8")

    def test_interrupted_english_setup_retries_offline_then_loads_and_restarts_cached(self):
        from flow.home.models import BY_VARIANT

        key = "v2-int8"
        home = self.session.home
        home.build_choices = (key, "int8")
        home.default_build = key
        english = FakeEngine("parakeet", variant=key)
        self.assertTrue(self.session.worker.swap(english))
        self.session.asr = english
        installed = False

        def download(variant, **kwargs):
            nonlocal installed
            if fetch.call_count == 1:
                raise parakeet.Cancelled()
            if fetch.call_count == 2:
                raise parakeet.NotAvailable("offline")
            installed = True

        parakeet.model_present.side_effect = lambda variant: installed and variant == key
        with mock.patch.object(parakeet, "fetch", side_effect=download) as fetch:
            for state in ("cancelled", "failed", "done"):
                home.stage_build(key)
                job = home.models.downloads.jobs()[BY_VARIANT[key].name]
                self.assertTrue(job.finished.wait(2))
                self.assertEqual(job.state, state)
                self.assertFalse(self.session.asr.loaded)
                self.assertEqual(reloaded(self.profile.path).speech_build, "")
            self.assertTrue(pump(self.session, lambda: self.profile.speech_build == key))
            self.assertTrue(english.loaded)
            saved = reloaded(self.profile.path)
            self.assertEqual(saved.speech_build, key)
            english.unload()
            home.stage_build(saved.speech_build)
            self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
            self.assertTrue(english.loaded)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [key, key, key])

    def test_english_gpu_start_failure_preserves_english_on_cpu(self):
        parakeet.gpu_backend.return_value = ("metal", "")
        gpu = FakeEngine("parakeet", variant="v2-gpu")
        self.assertTrue(self.session.worker.swap(gpu))
        self.session.asr = gpu
        self.session.home.build_choices = ("gpu", "v2-gpu")
        self.session.home.default_build = "v2-gpu"
        with mock.patch.object(gpu, "load", side_effect=parakeet.GpuStartFailed("bad device")):
            self.session.home.stage_build("v2-gpu")
            self.assertTrue(pump(self.session, lambda: self.session.engine_variant == "v2-int8"))
        self.assertEqual(reloaded(self.profile.path).speech_build, "v2-int8")

    def test_a_saved_build_that_fails_on_first_hold_can_be_repaired(self):
        saved = FakeEngine("parakeet", variant="int8")
        self.session.asr = saved
        self.profile.speech_build = "int8"
        with mock.patch.object(saved, "load", side_effect=RuntimeError("broken cache")):
            self.session._preload()
            self.session.pump_results()
        self.assertEqual(self.session.home.requested_build, "int8")
        self.assertEqual(self.session.engine_switch()["state"], "failed")
        self.assertEqual(self.profile.speech_build, "int8")


class TestSwitchingBetweenBuilds(_Case):
    """fp32 and int8 are different transcribers, so a build change is an engine change."""

    def test_the_build_is_made_and_remembered(self):
        self.switch("parakeet", "int8")
        self.assertEqual((self.session.engine, self.session.engine_variant),
                         ("parakeet", "int8"))
        self.assertEqual(self.built[0].variant, "int8")
        self.assertEqual(reloaded(self.profile.path).parakeet_model, "int8")

    def test_the_other_build_goes_through_the_same_swap_and_unloads_the_first(self):
        self.switch("parakeet", "int8")
        first = self.session.asr
        self.switch("parakeet", "fp32")
        self.assertEqual(self.session.engine_variant, "fp32")
        self.assertIs(self.session.worker._asr, self.session.asr)
        self.assertEqual(first.calls[-1], "unload")
        self.assertEqual(self.profile.parakeet_model, "fp32")

    def test_the_build_already_running_is_a_no_op(self):
        self.switch("parakeet", "int8")
        built = len(self.built)
        self.assertTrue(self.session.set_engine("parakeet", "int8"))
        self.assertEqual(len(self.built), built)

    def test_going_back_to_a_build_reuses_the_instance(self):
        self.switch("parakeet", "int8")
        int8 = self.session.asr
        self.switch("parakeet", "fp32")
        self.switch("parakeet", "int8")
        self.assertIs(self.session.asr, int8)
        self.assertEqual(len(self.built), 2)

    def test_no_variant_means_the_profiles_choice(self):
        self.profile.parakeet_model = "int8"
        self.switch("parakeet")
        self.assertEqual(self.session.engine_variant, "int8")

    def test_the_build_must_be_downloaded_and_must_exist(self):
        parakeet.model_present.side_effect = lambda key, model_dir=None: key == "fp32"
        self.assertFalse(self.session.set_engine("parakeet", "int8"))
        self.assertIn("download it first", notes(self.session)[-1])
        self.assertFalse(self.session.set_engine("parakeet", "fp16"))
        self.assertIn("does not know", notes(self.session)[-1])
        self.assertEqual(self.built, [])

    def test_a_build_change_while_decoding_is_queued_not_refused(self):
        self.switch("parakeet", "fp32")
        with mock.patch.object(type(self.session.worker), "busy",
                               new_callable=mock.PropertyMock, return_value=True):
            self.assertTrue(self.session.set_engine("parakeet", "int8"))
        self.assertEqual(self.session.engine_variant, "fp32")  # not yet
        self.assertEqual(self.session.engine_switch()["state"], "waiting")


class TestTheGpuBuild(_Case):
    """The GPU build goes through exactly the same swap, queue and refusals."""

    def installed(self, gpu=True):
        parakeet.model_present.side_effect = lambda key, model_dir=None: gpu or key != "gpu"

    def test_it_switches_and_is_remembered_like_any_other_build(self):
        self.installed()
        self.switch("parakeet", "gpu")
        self.assertEqual((self.session.engine, self.session.engine_variant),
                         ("parakeet", "gpu"))
        self.assertEqual(reloaded(self.profile.path).parakeet_model, "gpu")
        self.assertEqual(self.built[0].variant, "gpu")

    def test_the_old_engine_is_unloaded_only_after_the_swap(self):
        # The GPU build is loaded while Whisper still holds its memory, and Whisper is
        # released last: a load that runs out of video memory then fails with a reason
        # and leaves the engine that was working.
        self.installed()
        self.switch("parakeet", "gpu")
        self.assertEqual(self.whisper.calls[-1], "unload")
        self.assertEqual(self.built[0].calls[:1], ["load"])

    def test_a_load_that_fails_keeps_the_working_engine_and_says_why(self):
        self.installed()

        def no_memory(name, variant=None):
            engine = FakeEngine(name, variant=variant or "")
            engine.load = mock.Mock(side_effect=parakeet.NotAvailable(
                "not enough video memory for Parakeet on this GPU"))
            return engine

        self.session.engine_factory = no_memory
        self.session.set_engine("parakeet", "gpu")
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertIs(self.session.asr, self.whisper)
        self.assertTrue(self.whisper.loaded)
        status = self.session.engine_switch()
        self.assertEqual(status["state"], "failed")
        self.assertIn("not enough video memory", status["reason"])

    def test_it_is_refused_with_the_backends_reason_when_there_is_none(self):
        self.installed()
        with mock.patch.object(parakeet, "gpu_backend",
                               return_value=("", "no GPU with a CUDA or Vulkan driver")):
            self.assertFalse(self.session.set_engine("parakeet", "gpu"))
        self.assertIn("no GPU with a CUDA or Vulkan driver", notes(self.session)[-1])
        self.assertNotIn("add-on", notes(self.session)[-1])  # it needs none

    def test_it_needs_no_addon_so_a_missing_one_does_not_refuse_it(self):
        self.installed()
        parakeet.runtime_installed.return_value = (False, "missing")
        self.assertTrue(self.session.set_engine("parakeet", "gpu"))
        self.assertFalse(self.session.set_engine("parakeet", "fp32"))
        self.assertIn("Parakeet add-on", notes(self.session)[-1])

    def test_it_must_be_downloaded_first(self):
        self.installed(gpu=False)
        self.assertFalse(self.session.set_engine("parakeet", "gpu"))
        self.assertIn("download it first", notes(self.session)[-1])

    def test_a_busy_gpu_switch_queues_and_the_status_names_the_first_load(self):
        self.installed()
        self.session.gate.speaking = True
        self.assertTrue(self.session.set_engine("parakeet", "gpu"))
        status = self.session.engine_switch()
        self.assertEqual((status["state"], status["variant"]), ("waiting", "gpu"))
        self.assertEqual(status["eta_sec"], parakeet.load_seconds("gpu"))


class TestHardRefusalsStillRefuse(_Case):
    """What waiting would not cure is a refusal, with the reason."""

    def refused(self, why_part, name="parakeet"):
        self.assertFalse(self.session.set_engine(name))
        self.assertIn(why_part, notes(self.session)[-1])
        self.assertEqual(self.built, [])
        self.assertIs(self.session.asr, self.whisper)
        self.assertEqual(self.whisper.calls, [])  # not unloaded, not touched
        self.assertEqual(self.profile.engine, "")  # a refusal is not a choice either
        self.assertIsNone(self.session._pending_engine)  # and never queued

    def test_an_unknown_engine(self):
        self.refused("does not know", name="deepgram")

    def test_a_session_with_no_factory_cannot_switch(self):
        self.session.engine_factory = None
        self.refused("cannot switch")

    def test_parakeet_without_its_runtime_says_how_to_get_it(self):
        parakeet.runtime_installed.return_value = (False, "missing")
        self.refused("Parakeet add-on")
        self.assertIn('.[parakeet]', notes(self.session)[-1])

    def test_parakeet_without_its_model_says_to_download_it(self):
        parakeet.model_present.side_effect = lambda key, model_dir=None: False
        self.refused("download it first")

    def test_a_refusal_even_while_busy_is_still_a_refusal_and_not_a_queue(self):
        self.session.gate.speaking = True
        parakeet.runtime_installed.return_value = (False, "missing")
        self.refused("Parakeet add-on")

    def test_a_hard_refusal_takes_back_a_queued_choice(self):
        self.session.gate.speaking = True
        self.assertTrue(self.session.set_engine("parakeet"))
        self.assertFalse(self.session.set_engine("deepgram"))
        self.assertIsNone(self.session._pending_engine)

    def test_whisper_is_allowed_when_idle(self):
        self.assertEqual(self.session.engine_refusal("whisper"), "")

    def test_engine_refusal_still_answers_could_it_happen_right_now(self):
        self.assertEqual(self.session.engine_hard_refusal("parakeet"), "")
        self.session.gate.speaking = True
        self.assertIn("finish talking", self.session.engine_refusal("parakeet"))
        self.assertEqual(self.session.engine_hard_refusal("parakeet"), "")  # not hard


class TestBusyIsAQueue(_Case):
    """Being in use delays a switch; it does not refuse it."""

    def busy(self, reason="talking"):
        """Make the session busy for one reason; returns a function that clears it."""
        if reason == "talking":
            self.session.gate.speaking = True
            return lambda: setattr(self.session.gate, "speaking", False)
        if reason == "held":
            self.session._utter = [np.zeros(10, dtype=np.float32)]
            return lambda: setattr(self.session, "_utter", [])
        if reason == "decoding":
            patcher = mock.patch.object(type(self.session.worker), "busy",
                                        new_callable=mock.PropertyMock, return_value=True)
            patcher.start()
            return patcher.stop
        if reason == "reply":
            patcher = mock.patch.object(Session, "talking", new_callable=mock.PropertyMock,
                                        return_value=True)
            patcher.start()
            return patcher.stop
        raise AssertionError(reason)

    def test_each_kind_of_busy_queues_and_nothing_is_built(self):
        for reason in ("talking", "held", "decoding", "reply"):
            with self.subTest(reason=reason):
                session = Session(asr=FakeEngine("whisper"), mic=FakeMic(),
                                  profile=self.profile)
                self.addCleanup(session.close)
                session.engine_factory = self.session.engine_factory
                self.session, saved = session, self.session
                try:
                    clear = self.busy(reason)
                    self.assertTrue(session.set_engine("parakeet"))
                    self.assertEqual(session.engine_switch()["state"], "waiting")
                    self.assertEqual(session.engine, "whisper")
                    self.assertEqual(self.built, [])
                    self.assertIn("as soon as you are not talking", notes(session)[-1])
                    clear()
                finally:
                    self.session = saved
                self.built.clear()

    def test_it_is_applied_on_the_frame_the_session_goes_idle(self):
        clear = self.busy("talking")
        self.assertTrue(self.session.set_engine("parakeet", "int8"))
        self.session.pump_results()
        self.session.pump_results()
        self.assertEqual(self.built, [])  # still busy: never applied
        clear()
        self.session.pump_results()  # the frame the speech ended
        self.assertEqual(self.session.engine_switch()["state"], "loading")
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertEqual((self.session.engine, self.session.engine_variant),
                         ("parakeet", "int8"))
        self.assertEqual(reloaded(self.profile.path).parakeet_model, "int8")
        self.assertEqual(self.session.engine_switch()["state"], "done")

    def test_a_newer_choice_replaces_the_queued_one(self):
        clear = self.busy("talking")
        self.session.set_engine("parakeet", "int8")
        self.session.set_engine("parakeet", "fp32")
        self.assertEqual(self.session._pending_engine, ("parakeet", "fp32"))
        clear()
        self.assertTrue(pump(self.session, lambda: self.session.engine_variant == "fp32"))
        self.assertEqual(len(self.built), 1)  # int8 was never built

    def test_choosing_the_engine_already_running_cancels_it(self):
        clear = self.busy("talking")
        self.session.set_engine("parakeet")
        self.assertTrue(self.session.set_engine("whisper"))
        self.assertIsNone(self.session._pending_engine)
        self.assertIsNone(self.session.engine_switch())
        clear()
        self.session.pump_results()
        self.assertEqual(self.built, [])
        self.assertEqual(self.session.engine, "whisper")

    def test_it_can_be_cancelled_explicitly(self):
        clear = self.busy("talking")
        self.session.set_engine("parakeet")
        self.assertTrue(self.session.cancel_engine_switch())
        self.assertFalse(self.session.cancel_engine_switch())  # nothing left to cancel
        self.assertIn("cancelled", notes(self.session)[-1])
        clear()
        self.session.pump_results()
        self.assertEqual(self.built, [])

    def test_nothing_queued_costs_nothing_per_frame(self):
        self.session.pump_results()
        self.assertEqual(self.built, [])
        self.assertIsNone(self.session.engine_switch())

    def test_a_switch_asked_while_another_loads_waits_for_it_then_applies(self):
        self.gate = threading.Event()
        self.assertTrue(self.session.set_engine("parakeet", "fp32"))
        self.assertEqual(self.session.engine_switch()["state"], "loading")
        self.assertTrue(self.session.set_engine("parakeet", "int8"))  # queued, not refused
        self.assertEqual(self.session.engine_switch()["state"], "loading")
        self.gate.set()
        self.assertTrue(pump(self.session, lambda: self.session.engine_variant == "int8"))
        self.assertEqual(len(self.built), 2)

    def test_speech_during_the_load_goes_back_to_the_queue_keeping_what_loaded(self):
        self.gate = threading.Event()
        self.assertTrue(self.session.set_engine("parakeet"))
        new = self.built[0]
        self.session.gate.speaking = True  # they started talking while it loaded
        self.gate.set()
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertIs(self.session.asr, self.whisper)
        self.assertTrue(self.whisper.loaded)
        self.assertNotIn("unload", self.whisper.calls)
        self.assertNotIn("unload", new.calls)  # kept, so the retry does not reload it
        self.assertEqual(self.session.engine_switch()["state"], "waiting")
        self.session.gate.speaking = False
        self.assertTrue(pump(self.session, lambda: self.session.engine == "parakeet"))
        self.assertEqual(len(self.built), 1)
        self.assertEqual(new.calls.count("load"), 2)  # idempotent in the real transcriber

    def test_a_queued_switch_whose_runtime_vanished_fails_with_the_reason(self):
        clear = self.busy("talking")
        self.session.set_engine("parakeet")
        parakeet.runtime_installed.return_value = (False, "gone")
        clear()
        self.session.pump_results()
        status = self.session.engine_switch()
        self.assertEqual(status["state"], "failed")
        self.assertIn("Parakeet add-on", status["reason"])
        self.assertEqual(self.session.engine, "whisper")

    def test_an_engine_that_will_not_load_is_a_failure_the_page_can_read(self):
        def boom(name, variant=None):
            engine = FakeEngine(name)
            engine.load = mock.Mock(side_effect=RuntimeError("no memory"))
            return engine

        self.session.engine_factory = boom
        self.session.set_engine("parakeet", "int8")
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        status = self.session.engine_switch()
        self.assertEqual(status["state"], "failed")
        self.assertIn("no memory", status["reason"])
        self.assertEqual(status["variant"], "int8")


class TestTheStatusTheModelsPageReads(_Case):
    def test_nothing_is_going_on_by_default(self):
        self.assertIsNone(self.session.engine_switch())

    def test_loading_names_the_engine_and_how_long_it_usually_takes(self):
        self.gate = threading.Event()
        self.session.set_engine("parakeet", "int8")
        status = self.session.engine_switch()
        self.assertEqual((status["state"], status["engine"], status["variant"]),
                         ("loading", "parakeet", "int8"))
        self.assertEqual(status["eta_sec"], parakeet.LOAD_SEC["int8"])
        self.gate.set()
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))

    def test_done_is_shown_briefly_and_then_goes_away(self):
        self.switch("parakeet", "fp32")
        self.assertEqual(self.session.engine_switch()["state"], "done")
        with mock.patch("flow.session.time.monotonic",
                        return_value=time.monotonic() + 3600):
            self.assertIsNone(self.session.engine_switch())
        self.assertIsNone(self.session.engine_switch())  # and stays gone

    def test_a_failure_outlives_a_success(self):
        from flow.session import ENGINE_DONE_SEC, ENGINE_FAILED_SEC

        self.assertGreater(ENGINE_FAILED_SEC, ENGINE_DONE_SEC)

    def test_the_footer_engine_does_not_change_until_the_swap_has_happened(self):
        self.session.gate.speaking = True
        self.session.set_engine("parakeet")
        self.assertEqual(self.session.engine, "whisper")
        self.assertIs(self.session.asr, self.whisper)


class TestTheSwapItself(_Case):
    def test_a_decode_queued_during_the_load_blocks_the_swap_itself(self):
        # The worker's own lock is the last line: even if the busy check were skipped, a
        # queued decode refuses the swap rather than being handed another transcriber.
        worker = DecodeWorker(self.whisper)
        self.addCleanup(worker.close)
        with worker._cv:
            worker._finals.append((np.zeros(10, dtype=np.float32), None))
            self.assertFalse(worker.swap(FakeEngine("parakeet")))
            worker._finals.clear()
            self.assertTrue(worker.swap(FakeEngine("parakeet")))

    def test_closing_during_the_load_releases_what_was_loaded(self):
        self.gate = threading.Event()
        self.assertTrue(self.session.set_engine("parakeet"))
        new = self.built[0]
        self.session._closed = True
        self.gate.set()
        self.assertTrue(pump(self.session, lambda: not self.session._switching_engine))
        self.assertEqual(new.calls[-1], "unload")
        self.assertIs(self.session.asr, self.whisper)


class TestTheEngineIsAProfileSetting(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "profile.json"

    def test_it_defaults_to_unchosen_which_is_what_lets_auto_decide(self):
        # "" and not "whisper": a saved "whisper" is somebody's choice and `auto` leaves
        # it alone, so "never chose" has to be a different value (decisions.md 2026-10-05).
        self.assertEqual(Profile(self.path).engine, "")
        self.assertEqual(ENGINES, ("whisper", "parakeet"))

    def test_a_saved_whisper_is_a_choice_and_survives_a_round_trip(self):
        p = Profile(self.path)
        p.engine = "whisper"
        p.save()
        q = reloaded(self.path)
        self.assertEqual(q.engine, "whisper")
        self.assertNotIn("engine", q.faults)

    def test_it_round_trips(self):
        p = Profile(self.path)
        p.engine = "parakeet"
        p.save()
        q = reloaded(self.path)
        self.assertEqual(q.engine, "parakeet")
        self.assertNotIn("engine", q.faults)

    def test_a_bad_value_is_a_named_fault_and_falls_back_to_unchosen(self):
        self.path.write_text(json.dumps({"schema": 1, "engine": "deepgram"}),
                             encoding="utf-8")
        q = reloaded(self.path)
        self.assertEqual(q.engine, "")
        self.assertIn("engine", q.faults)

    def test_a_wrong_type_is_a_fault_too(self):
        self.path.write_text(json.dumps({"schema": 1, "engine": 7}), encoding="utf-8")
        q = reloaded(self.path)
        self.assertEqual(q.engine, "")

    def test_the_parakeet_build_round_trips_and_defaults_to_auto(self):
        p = Profile(self.path)
        self.assertEqual(p.parakeet_model, "auto")
        p.parakeet_model = "int8"
        p.save()
        self.assertEqual(reloaded(self.path).parakeet_model, "int8")

    def test_a_bad_parakeet_build_is_a_named_fault(self):
        self.path.write_text(json.dumps({"schema": 1, "parakeet_model": "fp16"}),
                             encoding="utf-8")
        q = reloaded(self.path)
        self.assertEqual(q.parakeet_model, "auto")
        self.assertIn("parakeet_model", q.faults)

    def test_the_profiles_choices_match_the_engines(self):
        from flow.profile import PARAKEET_MODELS

        self.assertEqual(PARAKEET_MODELS, parakeet.VARIANT_CHOICES)

    def test_an_older_profile_without_it_has_not_chosen(self):
        self.path.write_text(json.dumps({"schema": 1, "decode_device": "cpu"}),
                             encoding="utf-8")
        q = reloaded(self.path)
        self.assertEqual(q.engine, "")
        self.assertNotIn("engine", q.faults)


if __name__ == "__main__":  # pragma: no cover
    unittest.main(verbosity=2)


class TestTheTraceNamesTheEngineThatTookOver(_Case):
    """The startup identity names the engine running then. After a live switch every
    decode belongs to another one, so the switch writes the new engine's identity."""

    def test_a_switch_records_what_the_new_engine_says_about_itself(self):
        from flow.diag import Diag

        path = Path(self._tmp.name) / "diag.jsonl"
        self.session.diag = Diag(path)

        def factory(name, variant=None):
            engine = FakeEngine(name, None, variant or "")
            engine.identity = lambda: [("engine", f"{name}-{variant}"),
                                       ("model:x", "abc123")]
            return engine

        self.session.engine_factory = factory
        self.switch("parakeet", "fp32")
        got = {r["component"]: r["version"]
               for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())
               if r.get("kind") == "identity"}
        self.assertEqual(got, {"engine": "parakeet-fp32", "model:x": "abc123"})
