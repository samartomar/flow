"""Which copy this is, and the one flag that asks GitHub about it.

Two flags that both exit before Flow starts, and between them one property worth more
than either: **a launch asks GitHub about updates only when somebody has switched that
on.** `docs/architecture.md`'s "What leaves the machine" is an enumeration, and an
enumeration is only worth reading if it is complete — so the call-site test below is not
decoration, it is the assertion that keeps the document true. `tests/test_main.py`
carries the other half, that a real launch with the setting off opens no socket.

The exact printed lines are asserted rather than matched loosely. This is a one-shot
command whose entire output is one line: if the line is wrong, there is nothing else on
screen to correct it, and "prints something about an update" is not a behaviour anybody
can rely on. They are also asserted to encode on a legacy console code page, for the
reason `__main__.say` documents — a `UnicodeEncodeError` in place of an answer is the
failure mode the tag pattern in `flow/version.py` exists to prevent, and GitHub's answer
is the one string here that Flow did not write.
"""

import ast
import contextlib
import importlib.util
import io
import json
import sys
import tomllib
import unittest
import urllib.error
from pathlib import Path, PurePath
from unittest import mock

_HAS_TK = importlib.util.find_spec("tkinter") is not None

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from flow import version as version_mod  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

#: The version these tests hold, pinned rather than read off the installed metadata.
#: Half this file is about a comparison, and a fixture that moved with every release
#: would take the assertions about that comparison with it.
HERE = "0.5.1"


class _Answer:
    """The two things `check_update` asks of a `urlopen` result, and nothing else."""

    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> "_Answer":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def read(self, size: int = -1) -> bytes:
        return self.body if size is None or size < 0 else self.body[:size]


def answers(body: bytes) -> mock.Mock:
    """A `urlopen` that hands back `body` however it is called."""
    return mock.Mock(return_value=_Answer(body))


def released(tag: str) -> mock.Mock:
    """GitHub answering as it really does: one object, with the tag among its fields."""
    return answers(json.dumps({"tag_name": tag, "name": tag, "draft": False}).encode())


def refuses(error: Exception) -> mock.Mock:
    return mock.Mock(side_effect=error)


def holding(here: str | None):
    """This machine holding version `here`, or `None` for a copy with no metadata.

    `importlib.metadata.version` is patched rather than the module's own `version()`, so
    the resolution under test is the real one — the same seam `test_diag.py` uses.
    """
    if here is None:
        return mock.patch("importlib.metadata.version", side_effect=Exception("nope"))
    return mock.patch("importlib.metadata.version", return_value=here)


def run_flag(argv, urlopen=None, here=HERE):
    """`flow <argv>`, with the metadata and GitHub's answer both decided here."""
    import flow.__main__ as mod

    out = io.StringIO()
    with holding(here), \
            mock.patch("urllib.request.urlopen",
                       urlopen or refuses(AssertionError("asked GitHub"))), \
            contextlib.redirect_stdout(out):
        code = mod.main(list(argv))
    return code, out.getvalue()


def run_version(here=HERE) -> tuple[object, str]:
    """`flow --version`, whose exit is the behaviour, so it is caught rather than raised.

    The opener is booby-trapped as it is everywhere else in this file: the version is
    read off this machine, and asking anybody about it is the other flag's job.
    """
    import flow.__main__ as mod

    out, code = io.StringIO(), "did not exit"
    with holding(here), \
            mock.patch("urllib.request.urlopen",
                       refuses(AssertionError("--version asked GitHub"))), \
            contextlib.redirect_stdout(out):
        try:
            mod.main(["--version"])
        except SystemExit as left:
            code = left.code
    return code, out.getvalue()


def check(urlopen, here=HERE) -> tuple[int, str]:
    """`flow --check-update`, returning the exit code and the one line it printed."""
    code, out = run_flag(["--check-update"], urlopen, here=here)
    assert out.count("\n") == 1, f"one line, not {out.count(chr(10))}: {out!r}"
    return code, out.rstrip("\n")


class TestTheVersionFlagAnswersFromTheMetadata(unittest.TestCase):
    """`flow --version`, which is the question a download link cannot answer.

    The link always serves the newest zip, so the only thing a user cannot find out for
    themselves is which copy is already on their disk. If this resolves to the wrong
    number — or to a traceback — every bug report that quotes it is quoting a fiction.
    """

    def test_it_prints_the_version_and_exits_where_help_exits(self):
        code, _out = run_version("1.2.3")
        self.assertEqual(code, 0)

    def test_and_the_line_is_the_product_and_the_number(self):
        _code, out = run_version("1.2.3")
        self.assertEqual(out, "flow 1.2.3\n")

    def test_the_number_is_the_one_pyproject_carries(self):
        # The source of truth is `pyproject.toml`, because that is what `release.yml`
        # gates a tag against — a flag that answered from anywhere else could disagree
        # with the zip it was built into and nothing would notice.
        if version_mod.version() == version_mod.UNKNOWN:
            raise unittest.SkipTest("flow is not installed here; no metadata to read")
        declared = tomllib.loads(
            (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        )["project"]["version"]
        self.assertEqual(version_mod.version(), declared)

    def test_missing_metadata_is_an_answer_rather_than_a_traceback(self):
        # The source-checkout edge, and the frozen-bundle edge with it: PyInstaller
        # collects modules and not distributions, so a bundle built without
        # `copy_metadata("flow")` lands here too. Defined, both times.
        import importlib.metadata as md

        with mock.patch("importlib.metadata.version",
                        side_effect=md.PackageNotFoundError("flow")):
            self.assertEqual(version_mod.version(), version_mod.UNKNOWN)

    def test_and_so_is_a_metadata_layer_that_raises_something_else(self):
        # A half-written `dist-info` does not raise `PackageNotFoundError`, and nothing
        # about identifying yourself is worth ending a launch over.
        with holding(None):
            self.assertEqual(version_mod.version(), version_mod.UNKNOWN)

    def test_the_flag_still_prints_one_line_when_there_is_no_metadata(self):
        # argparse fills the version text to the terminal width, so a long answer would
        # arrive wrapped — and "one line" is the whole contract of both these flags.
        code, out = run_version(None)
        self.assertEqual(code, 0)
        self.assertEqual(out, f"flow {version_mod.UNKNOWN}\n")


class TestTheUpdateCheckSaysExactlyOneThing(unittest.TestCase):
    """Every answer `--check-update` can give, asserted to the character.

    The exit code is asserted beside each one because it carries what the line cannot:
    0 when the check ran and 1 when it could not, so a script wrapping this can tell
    "nothing newer" from "no answer" without parsing English.
    """

    def test_a_newer_release_is_named_along_with_the_page_it_is_on(self):
        with mock.patch.object(sys, "platform", "win32"):
            code, line = check(released("v0.6.0"))
        self.assertEqual(code, 0)
        self.assertEqual(line, "flow 0.6.0 is out (you have 0.5.1) - "
                               "https://github.com/samartomar/flow/releases")

    def test_a_mac_checkout_is_not_sent_to_windows_downloads(self):
        # Every asset on the releases page is a Windows build; a Mac runs from a checkout.
        with mock.patch.object(sys, "platform", "darwin"):
            code, line = check(released("v0.6.0"))
        self.assertEqual(code, 0)
        self.assertEqual(line, "flow 0.6.0 is out (you have 0.5.1) - "
                               "on a Mac, update the checkout: git pull, then uv sync")
        line.encode("ascii")  # a startup line, like every other

    def test_a_frozen_mac_build_is_sent_to_the_releases_page(self):
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(sys, "frozen", True, create=True):
            _code, line = check(released("v0.6.0"))
        self.assertTrue(line.endswith("https://github.com/samartomar/flow/releases"))

    def test_the_same_number_back_is_the_end_of_it(self):
        code, line = check(released("v0.5.1"))
        self.assertEqual(code, 0)
        self.assertEqual(line, "flow 0.5.1 is the newest release")

    def test_a_tag_without_the_v_is_read_the_same_way(self):
        # GitHub hands back whatever was tagged, and `v` is a convention rather than a
        # rule. A leading letter must not be able to turn "same version" into "newer".
        _code, line = check(released("0.5.1"))
        self.assertEqual(line, "flow 0.5.1 is the newest release")

    def test_a_copy_ahead_of_the_newest_tag_is_told_that_rather_than_rounded(self):
        # What a bumped-but-untagged working tree sees. "You are up to date" would be a
        # different fact, and the person holding this copy is the one who would notice.
        code, line = check(released("v0.5.0"))
        self.assertEqual(code, 0)
        self.assertEqual(line, "flow 0.5.1 is newer than the newest release (0.5.0) - "
                               "nothing to update to")

    def test_the_comparison_is_numbers_and_not_text(self):
        # `"0.10.0" < "0.5.1"` as strings, which would hide a release from everybody
        # holding the version before it. The one case where getting this wrong is
        # silent, so it is pinned rather than left to the pair of tests above.
        _code, line = check(released("v0.10.0"))
        self.assertIn("0.10.0 is out", line)

    def test_an_offline_machine_gets_a_reason_and_a_nonzero_exit(self):
        code, line = check(refuses(urllib.error.URLError("no route to host")))
        self.assertEqual(code, 1)
        self.assertEqual(line, "could not check for updates: no answer from GitHub "
                               "within 3s - offline, or blocked")

    def test_a_read_timeout_reads_the_same_as_being_offline(self):
        # Same sentence on purpose: from the prompt they are the same event, and a
        # second wording would be a distinction nobody can act on.
        code, line = check(refuses(TimeoutError("timed out")))
        self.assertEqual(code, 1)
        self.assertIn("no answer from GitHub within 3s", line)

    def test_being_rate_limited_says_so_instead_of_saying_forbidden(self):
        # 403 is what an anonymous caller past the hourly allowance gets, and
        # "forbidden" reads like a permissions problem somebody has to fix — when the
        # fix is to come back later.
        code, line = check(refuses(urllib.error.HTTPError(
            version_mod.LATEST_URL, 403, "rate limit exceeded", {}, None)))
        self.assertEqual(code, 1)
        self.assertEqual(line, "could not check for updates: GitHub answered HTTP 403 "
                               "- rate-limited, so try again later")

    def test_any_other_http_answer_names_its_code(self):
        code, line = check(refuses(urllib.error.HTTPError(
            version_mod.LATEST_URL, 404, "Not Found", {}, None)))
        self.assertEqual(code, 1)
        self.assertEqual(line, "could not check for updates: GitHub answered HTTP 404")

    def test_a_page_that_is_not_json_is_named_as_that(self):
        # The captive-portal shape: something answered, and it was not GitHub.
        code, line = check(answers(b"<html>sign in to continue</html>"))
        self.assertEqual(code, 1)
        self.assertEqual(line, "could not check for updates: GitHub's answer was "
                               "not JSON")

    def test_json_with_no_tag_in_it_is_named_as_that(self):
        code, line = check(answers(json.dumps({"message": "Not Found"}).encode()))
        self.assertEqual(code, 1)
        self.assertEqual(line, "could not check for updates: GitHub's answer carried "
                               "no release number")

    def test_and_so_is_json_that_is_not_even_an_object(self):
        code, line = check(answers(b"[1, 2, 3]"))
        self.assertEqual(code, 1)
        self.assertIn("carried no release number", line)

    def test_a_tag_that_is_not_a_release_number_is_refused_rather_than_echoed(self):
        # The refusal that keeps the line printable: whatever comes back is
        # server-controlled text on its way to a console that may be cp437, so it is
        # matched against the shape this project cuts tags in before it is repeated.
        for tag in ("nightly", "v1.0–beta", "v" + "9" * 64):
            with self.subTest(tag=tag):
                code, line = check(released(tag))
                self.assertEqual(code, 1)
                self.assertEqual(line, "could not check for updates: GitHub's answer "
                                       "carried no release number")

    def test_a_copy_with_no_metadata_says_it_has_nothing_to_compare(self):
        # The check is a comparison and half of it is missing, so it is refused with the
        # reason rather than answered with a guess — and refused here, without putting a
        # question to GitHub whose answer could not have been used either way.
        urlopen = released("v9.9.9")
        code, out = run_flag(["--check-update"], urlopen, here=None)
        self.assertEqual(code, 1)
        self.assertEqual(urlopen.call_count, 0)
        self.assertEqual(out.strip(), "could not check for updates: this copy carries "
                                      "no package metadata, so there is no version to "
                                      "compare a release against")

    def test_oversized_response_is_refused(self):
        huge = b"{" + b" " * (version_mod.MAX_RESPONSE_BYTES + 10) + b"}"
        code, line = check(answers(huge))
        self.assertEqual(code, 1)
        self.assertIn("too large", line)
        line.encode("cp437")
        line.encode("ascii")

    def test_unsafe_url_or_redirect_is_refused(self):
        with mock.patch.object(version_mod, "LATEST_URL", "http://example.com/latest"):
            code, line = check(released("v0.6.0"))
        self.assertEqual(code, 1)
        self.assertIn("not valid", line)

        class _RedirectedAnswer(_Answer):
            def geturl(self) -> str:
                return "https://evil.example/latest"

        opener = mock.Mock(return_value=_RedirectedAnswer(b'{"tag_name":"v9.9.9"}'))
        code, line = check(opener)
        self.assertEqual(code, 1)
        self.assertIn("redirected", line)

    def test_prerelease_versions_order_before_final_releases(self):
        code, line = check(released("v0.8.4"), here="0.8.4-rc1")
        self.assertEqual(code, 0)
        self.assertIn("0.8.4 is out (you have 0.8.4-rc1)", line)
        code, line = check(released("v0.8.4-rc1"), here="0.8.4")
        self.assertEqual(code, 0)
        self.assertIn("0.8.4 is newer than the newest release (0.8.4-rc1)", line)
        code, line = check(released("v0.8.4-rc2"), here="0.8.4-rc1")
        self.assertEqual(code, 0)
        self.assertIn("0.8.4-rc2 is out", line)
        code, line = check(released("v0.8.4+build5"), here="0.8.4")
        self.assertEqual(code, 0)
        self.assertEqual(line, "flow 0.8.4 is the newest release")

    def test_the_request_names_flow_and_says_nothing_else_about_this_copy(self):
        # GitHub's API refuses a request with no User-Agent, so there has to be one; it
        # carries no version because the comparison happens here, after the answer
        # arrives. This is the assertion behind the architecture doc's claim that the
        # request carries nothing but the request.
        urlopen = released("v0.5.1")
        check(urlopen)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, version_mod.LATEST_URL)
        self.assertEqual(list(request.header_items()), [("User-agent", "flow")])
        self.assertIsNone(request.data)
        self.assertNotIn(HERE, request.full_url)


class TestNothingChecksOnItsOwn(unittest.TestCase):
    """The property the privacy claim rests on, asserted structurally.

    `docs/architecture.md` § "What leaves the machine" is an enumeration, and it is only
    worth reading if it is complete. A background check added later would not fail any
    other test in this suite — it would just quietly make that document a description of
    the common case. So the call sites are counted.
    """

    def test_the_only_things_in_the_package_that_call_it_are_the_two_you_asked(self):
        """Count `check_update` call and import sites recursively by AST."""
        callers = set()
        importers = set()
        for path in sorted((ROOT / "flow").rglob("*.py")):
            rel = path.relative_to(ROOT / "flow").as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id == "check_update":
                        callers.add(rel)
                    elif isinstance(node.func, ast.Attribute) and node.func.attr == "check_update":
                        callers.add(rel)
                if isinstance(node, ast.ImportFrom) and any(
                        alias.name == "check_update" for alias in node.names):
                    importers.add(rel)
        self.assertEqual(callers, {"__main__.py", "home/services/settings.py"})
        self.assertEqual(importers, {"__main__.py", "home/api.py", "home/services/settings.py"})

    def test_and_nothing_else_in_the_package_opens_a_url(self):
        """Recursive AST check for URL openers, HTTP clients, sockets, and downloaders."""
        urllib_users = set()
        http_client_users = set()
        socket_conn_users = set()
        socket_users = set()
        third_party_net: dict[str, set[str]] = {}
        shell_dl_users = set()
        installer_users = set()
        net_pkgs = {
            "edge_tts", "aiortc", "aiohttp", "httpx",
            "requests", "websockets", "huggingface_hub",
        }
        for path in sorted((ROOT / "flow").rglob("*.py")):
            rel = path.relative_to(ROOT / "flow").as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"))
            env: dict[str, str] = {}
            for node in ast.walk(tree):
                if (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)):
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        env[node.targets[0].id] = node.value.value
                    elif (isinstance(node.value, ast.Call)
                          and isinstance(node.value.func, ast.Name)
                          and node.value.func.id == "Path"
                          and node.value.args
                          and isinstance(node.value.args[0], ast.Constant)
                          and isinstance(node.value.args[0].value, str)):
                        env[node.targets[0].id] = node.value.args[0].value
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if alias.name == "urllib.request":
                            urllib_users.add(rel)
                        elif alias.name == "http.client":
                            http_client_users.add(rel)
                        elif top in net_pkgs:
                            third_party_net.setdefault(top, set()).add(rel)
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    top = mod.split(".")[0]
                    names = {a.name for a in node.names}
                    if mod == "urllib.request" or (mod == "urllib" and "request" in names):
                        urllib_users.add(rel)
                    elif mod == "http.client" or (mod == "http" and "client" in names):
                        http_client_users.add(rel)
                    elif mod == "socket":
                        if "create_connection" in names:
                            socket_conn_users.add(rel)
                        if "socket" in names:
                            socket_users.add(rel)
                    elif mod == "asyncio" and ({"open_connection", "create_connection"} & names):
                        socket_conn_users.add(rel)
                    elif top in net_pkgs:
                        third_party_net.setdefault(top, set()).add(rel)
                elif isinstance(node, ast.Attribute):
                    if node.attr in ("urlopen", "build_opener", "urlretrieve"):
                        urllib_users.add(rel)
                    elif node.attr in ("HTTPConnection", "HTTPSConnection"):
                        http_client_users.add(rel)
                    elif node.attr in ("create_connection", "open_connection"):
                        socket_conn_users.add(rel)
                    elif (node.attr == "socket"
                          and isinstance(node.value, ast.Name)
                          and node.value.id == "socket"):
                        socket_users.add(rel)
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in ("run", "Popen", "call", "check_call", "check_output",
                                          "system", "popen"):
                        texts: list[str] = []
                        for sub in ast.walk(node):
                            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                                texts.append(sub.value)
                            elif isinstance(sub, ast.Name) and sub.id in env:
                                texts.append(env[sub.id])
                        for text in texts:
                            for word in text.lower().split():
                                p = PurePath(word)
                                if p.name in ("curl", "wget") or p.stem in ("curl", "wget"):
                                    shell_dl_users.add(rel)
                                if p.name in ("pip", "brew") or p.stem in ("pip", "brew"):
                                    installer_users.add(rel)
        self.assertEqual(
            urllib_users,
            {"version.py", "parakeet.py", "google_drive.py", "desktop_release.py",
             "home/voicepacks.py"},
        )
        self.assertEqual(http_client_users, {"desktop_local.py", "parakeet.py"})
        self.assertEqual(socket_conn_users, set())
        self.assertEqual(socket_users, {"desktop_splash.py", "parakeet.py"})
        self.assertEqual(third_party_net, {"aiortc": {"live.py"}, "edge_tts": {"edge.py"}})
        self.assertEqual(shell_dl_users, set())
        self.assertEqual(installer_users, {"desktop_splash.py"})


class TestEveryLineSurvivesALegacyConsole(unittest.TestCase):
    """`say()` prints these, and a redirected stdout uses the locale encoding.

    A cp437 console cannot encode an en-dash, so a line carrying one raises
    `UnicodeEncodeError` instead of printing — and for a one-shot flag that line is the
    entire output. GitHub's tag is the one string here Flow did not write, which is why
    it is in the list twice: once as a number, once as something with a dash in it.
    """

    def lines(self) -> list[str]:
        out = [f"flow {version_mod.UNKNOWN}", "flow 1.2.3"]
        for urlopen in (released("v9.9.9"), released("v0.5.1"), released("v0.0.1"),
                        released("v1.0–beta"), released("nightly"),
                        answers(b"not json"), answers(b"{}"),
                        refuses(urllib.error.URLError("no route")),
                        refuses(TimeoutError()),
                        refuses(urllib.error.HTTPError(
                            version_mod.LATEST_URL, 403, "no", {}, None)),
                        refuses(urllib.error.HTTPError(
                            version_mod.LATEST_URL, 500, "no", {}, None)),
                        refuses(RuntimeError("something else entirely"))):
            with holding(HERE), mock.patch("urllib.request.urlopen", urlopen):
                out.append(version_mod.check_update()[0])
        with holding(None):
            out.append(version_mod.check_update()[0])
        return out

    def test_every_line_either_flag_can_print_encodes_to_cp437_and_ascii(self):
        for line in self.lines():
            with self.subTest(line=line):
                line.encode("cp437")
                line.encode("ascii")

    def test_and_every_one_of_them_is_a_single_line(self):
        for line in self.lines():
            with self.subTest(line=line):
                self.assertNotIn("\n", line)


@unittest.skipUnless(_HAS_TK, "headless python without tkinter")
class TestTheHelpSheetNamesIt(unittest.TestCase):
    """The GUI half of "which copy is this".

    Startup says the version into a console a GUI user does not have open — the same
    gap the welcome card was built for (decisions.md 2026-08-03). The sheet is the
    surface that is always reachable, so the number is on it, at the bottom, where it
    answers the question without becoming part of the reading.
    """

    def sheet(self, here=HERE) -> list[tuple[str, str, str]]:
        import flow.ui as ui

        shown: list[list] = []
        pill = ui.Pill.__new__(ui.Pill)
        pill.session = mock.Mock(send_words=("goose", "enter goose"), workspace=None)
        pill.hotkeys = None
        pill.lite = True
        pill._help = mock.Mock(show=shown.append)
        with holding(here):
            pill._open_commands()
        return shown[0]

    def test_the_last_row_is_the_version_and_nothing_else(self):
        self.assertEqual(self.sheet()[-1], ("note", f"Flow {HERE}", ""))

    def test_it_is_below_everything_the_sheet_says_about_this_machine(self):
        # Unobtrusive is the requirement: a version banner at the top would push the
        # combos somebody opened the sheet to read further down it.
        rows = self.sheet()
        flat = " ".join(left for _kind, left, _right in rows[:-1])
        self.assertIn("Talking to the draft", flat)
        self.assertNotIn(HERE, flat)

    def test_and_it_fits_the_row_budget_even_with_no_metadata(self):
        # The window draws one line per row and does not wrap — a row over budget runs
        # off the edge rather than wrapping — and this row is built in `ui.py` without
        # going through `help._fitted`, so the budget is kept by keeping the string
        # short. `version.UNKNOWN` is the longest it can be.
        from flow.help import MAX_NOTE

        row = self.sheet(here=None)[-1]
        self.assertEqual(row[1], f"Flow {version_mod.UNKNOWN}")
        self.assertLessEqual(len(row[1]), MAX_NOTE)


if __name__ == "__main__":
    unittest.main()
