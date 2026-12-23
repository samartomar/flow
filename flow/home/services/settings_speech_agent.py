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
