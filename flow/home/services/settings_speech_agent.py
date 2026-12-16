"""Speech-build presentation and download actions for Settings."""

from ..models import BY_VARIANT, human


def speech_card(api) -> dict:
    from ..api import ENGINE_NAMES

    asr = getattr(api.session, "asr", None)
    engine = getattr(asr, "engine", "") or ""
    variant = getattr(asr, "variant", "") or getattr(api.profile, "speech_build", "") \
        if api.profile is not None else getattr(asr, "variant", "") or ""
    names = getattr(asr, "names", ()) if engine == "whisper" else ()
    active = variant or (names[-1] if names else ENGINE_NAMES.get(engine, engine or "Speech model"))
    spec = BY_VARIANT.get(variant)
    configured = list(getattr(api.home, "build_choices", ()) or ())
    choices = list(dict.fromkeys(choice for choice in configured if choice in BY_VARIANT))
    card = {
        "active": active,
        "engine": engine,
        "state": "loading" if getattr(asr, "loading", False)
        else "ready" if getattr(asr, "loaded", False) else "not loaded",
        "size_text": human(spec.size) if spec is not None else "",
        "choices": choices if len(choices) >= 2 else [],
        "show_selector": len(choices) >= 2,
        "dictation_available": bool(getattr(asr, "loaded", False)),
        "download": None,
    }

    requested = getattr(api.home, "requested_build", "") or variant
    card["requested"] = requested if requested in choices else active
    requested_spec = BY_VARIANT.get(requested)
    if requested_spec is None:
        return card
    job = api.home.models.downloads.jobs().get(requested_spec.name)
    if job is None or job.state not in ("running", "paused", "failed"):
        return card
    card["state"] = "downloading" if job.state == "running" else job.state
    card["download"] = {
        **job.public(),
        "name": job.name,
        "build": requested,
        "done_text": human(job.done),
        "total_text": human(job.total),
    }
    return card


def change_build(api, body: dict) -> None:
    from ..api import ApiError

    action = body.get("action", "")
    if not action:
        api.model_build(body)
        return
    if action not in ("pause", "resume"):
        raise ApiError("the model action is pause or resume")
    variant = body.get("build") or getattr(api.home, "requested_build", "") \
        or getattr(api.session, "engine_variant", "")
    spec = BY_VARIANT.get(variant)
    if spec is None:
        raise ApiError("name the model download")
    downloads = api.home.models.downloads
    changed = downloads.pause(spec.name) if action == "pause" else downloads.resume(spec.name)
    if not changed:
        raise ApiError("that download is not in a state for this action")


def _has_live(api) -> bool:
    import sys

    return (sys.platform == "darwin" and api.profile is not None
            and getattr(api.session, "ask_live", None) is not None)


def live_settings(api) -> dict:
    result = {}
    if getattr(api.session, "ask_live", None) is not None and api.profile:
        result = {"hands_free_enter": api.profile.send_enter_word,
                  "hands_free_excerpts": api.profile.hands_free_excerpts}
    if not _has_live(api):
        return result
    from ...live_models import packs

    return {**result, "ask_live": {
        "enabled": bool(getattr(api.profile, "ask_live_enabled", False)),
        "packs": [{**pack, "size": human(pack["bytes"])} for pack in packs()],
    }}


def change_live(api, body: dict) -> None:
    from ..api import ApiError

    if set(body) == {"hands_free_excerpts"}:
        enabled = body["hands_free_excerpts"]
        if not isinstance(enabled, bool) or not api.profile:
            raise ApiError("Choose whether to include project excerpts")

        def save_excerpts():
            before = api.profile.hands_free_excerpts
            api.profile.hands_free_excerpts = enabled
            if not api.profile.save():
                api.profile.hands_free_excerpts = before
                raise ApiError("Could not save the project preference")

        api._call(save_excerpts)
        return
    if not _has_live(api):
        raise ApiError("Ask Live is available in the Mac app with a saved profile", 404)

    if set(body) == {"enabled"} and isinstance(body["enabled"], bool):
        def apply():
            profile = api.profile
            before = profile.ask_live_enabled
            profile.ask_live_enabled = body["enabled"]
            if not profile.save():
                profile.ask_live_enabled = before
                raise ApiError("Could not save the Ask Live preference")
            if not profile.ask_live_enabled:
                api.session.ask_live.stop()

        api._call(apply)
        return

    from ...live_models import change, packs

    action, key = body.get("action"), body.get("pack")
    if (set(body) != {"pack", "action"} or action not in ("download", "cancel", "remove")
            or not any(pack["id"] == key for pack in packs())):
        raise ApiError("Choose an available Live model and action")
    if action == "remove":
        api._call(lambda: api.session.ask_live.stop())
    try:
        change(key, action)
    except (OSError, ValueError) as exc:
        raise ApiError(str(exc), 409) from exc
