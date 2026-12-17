"""Speech-build presentation and download actions for Settings."""

from ..models import BY_VARIANT, human


def speech_card(api) -> dict:
    from ..api import ENGINE_NAMES

    asr = api.session.asr
    builds = api._speech_builds()
    active = builds["active_build"] or {}
    options = builds["options"]
    choices = [row["key"] for row in options]
    status = builds["switch"] or {}
    state = status.get("state")
    if not builds["requested"] or state in (None, "done"):
        state = "ready" if asr.loaded else "loading" if getattr(asr, "loading", False) else "not loaded"
    label = active.get("label") or ENGINE_NAMES.get(builds["engine"], builds["engine"])
    card = {
        "active": builds["active"], "engine": builds["engine"],
        "label": label if asr.loaded else "Not loaded",
        "backend": builds["backend"], "options": options,
        "active_build": active, "requested": builds["requested"],
        "state": state, "reason": status.get("reason", ""),
        "choices": choices if len(choices) >= 2 else [],
        "show_selector": len(choices) >= 2,
        "dictation_available": bool(asr.loaded),
        "download": None,
    }
    if "downloaded" in status:
        card["download"] = {**status, "build": status["variant"],
                            "done_text": status["downloaded"], "total_text": status["download_size"]}
    return card


def change_build(api, body: dict) -> None:
    from ..api import ApiError

    action = body.get("action", "")
    if action == "cancel":
        api.model_build_cancel({})
        return
    if not action:
        api.model_build(body)
        return
    if action not in ("pause", "resume"):
        raise ApiError("the model action is pause, resume or cancel")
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
