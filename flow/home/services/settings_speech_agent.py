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
