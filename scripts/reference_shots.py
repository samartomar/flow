"""Build and run equivalent reference/production visual-capture plans.

The acceptance matrix and every output path are external to the checkout. Plan
creation is deterministic; a run writes full-resolution PNGs and a manifest that
distinguishes visual mismatches, missing captures, and unverified coverage.

    uv run --no-sync python scripts/reference_shots.py \
      --matrix /path/ACCEPTANCE_MATRIX.md --plan /path/capture-plan.json
    uv run --no-sync --with pillow --with playwright python scripts/reference_shots.py \
      --plan /path/capture-plan.json --out /path/capture-run --id FR01
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import shlex
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCHEMA = "flow-visual-capture-plan/v1"
ROW_RE = re.compile(r"^\| ((?:DS|H|P|FW|PIL|S|FR|OS)\d+) \|")
PROFILES = ("SYS", "H", "C", "FW", "PILL", "SET-C", "SET", "FR", "OS")


def _outside_repo(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    if resolved == REPO or REPO in resolved.parents:
        raise ValueError(f"capture plans and outputs must be outside the repository: {resolved}")
    return resolved


def _parse_row(line: str, previous_production: str) -> dict:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    row_id = cells[0]
    paths = re.findall(r"design/redesign/[A-Za-z0-9_./-]+\.html", line)
    if not paths:
        raise ValueError(f"{row_id}: no exact reference HTML path")
    body = cells[1:-3]
    if len(body) >= 4:
        state, production, required = body[0], body[2], "; ".join(body[3:])
    elif len(body) == 3 and ".html" in body[1]:
        state, production, required = body[0], previous_production, body[2]
    elif len(body) == 3:
        state, production, required = body
    else:
        raise ValueError(f"{row_id}: incomplete matrix row: {len(cells)} cells")
    state = re.sub(r"`?design/redesign/[A-Za-z0-9_./-]+\.html`?", "", state).strip()
    match = re.search(r"(?:^|[; ])(SYS|SET-C|SET|PILL|FW|FR|OS|H|C)(?:[; ]|$)", required)
    if not match:
        raise ValueError(f"{row_id}: no capture profile in {required!r}")
    return {
        "id": row_id,
        "state": state,
        "reference_html": paths[0],
        "production": production.replace("`", ""),
        "profile": match.group(1),
        "fixture_interaction": required,
        "existing_capture": cells[-3],
        "ticket": cells[-2],
        "current_status": cells[-1],
        "source_row": line,
    }


def _platforms(row_id: str) -> list[str]:
    if row_id in ("DS21", "DS22"):
        return ["macos", "windows"]
    if row_id.startswith("FW"):
        return ["windows"] if row_id == "FW14" else ["macos", "windows"]
    if row_id.startswith("PIL"):
        return ["macos", "windows"]
    if row_id.startswith("OS"):
        return ["macos"] if int(row_id[2:]) <= 10 else ["windows"]
    return ["browser"]


def _capture_adapter(row: dict) -> tuple[str | None, str | None, str]:
    row_id = row["id"]
    if row_id.startswith("FR"):
        return (
            "browser-first-run",
            Path(row["reference_html"]).stem,
            "Real Home server/API/HTML/CSS/JS with the capture fixture; real native "
            f"interaction and independent pair review remain unverified ({row['ticket']}).",
        )
    if row_id.startswith(("H", "P")):
        return (
            None,
            None,
            f"No drawing-equivalent controlled fixture seam; blocked for {row['ticket']}, "
            "not substituted with the existing non-equivalent demo fixture.",
        )
    if row_id.startswith("S"):
        return (
            None,
            None,
            f"The exact Settings state/fixture interaction seam is not implemented; "
            f"blocked for {row['ticket']}.",
        )
    if row_id == "FW14" or row_id.startswith("OS") and int(row_id[2:]) >= 11:
        return None, None, f"Windows-only native capture is unavailable on macOS ({row['ticket']})."
    if row_id in ("DS21", "DS22") or row_id.startswith(("FW", "PIL", "OS")):
        return (
            None,
            None,
            "Native Screen Recording (`screencapture`) is blocked: Terminal.app lacks "
            "Screen & System Audio Recording permission; platform/lifecycle proof "
            f"remains with {row['ticket']}.",
        )
    return (
        None,
        None,
        f"Component coverage spans real web/Tk/native consumers; no equivalent "
        f"production adapter is available yet ({row['ticket']}).",
    )


def _cases(row: dict) -> list[dict]:
    profile = row["profile"]
    viewports = [[1440, 900], [900, 900]] if profile == "SYS" else [[1440, 900]]
    if profile in ("C", "SET-C"):
        viewports = [[1024, 768]]
    themes = ["light", "dark"] if profile in ("SYS", "OS", "PILL") else ["light", "dark", "system"]
    text_scales = [100] if profile == "OS" else ([100, 300] if profile == "PILL" else [100, 200])
    adapter, production_state, reason = _capture_adapter(row)
    cases = []
    for platform in _platforms(row["id"]):
        for viewport in viewports:
            for theme in themes:
                for text_scale in text_scales:
                    for device_scale in (1, 2):
                        case = {
                            "id": f"{row['id']}-{platform}-{viewport[0]}-{theme}-{text_scale}-{device_scale}x",
                            "platform": platform,
                            "viewport": viewport,
                            "theme": theme,
                            "text_scale": text_scale,
                            "device_scale": device_scale,
                            "capture_adapter": adapter,
                            "production_state": production_state,
                            "status": "unverified",
                            "reason": reason,
                        }
                        if platform == "windows" and adapter is None:
                            case["reason"] = (
                                "Windows-only native capture is unavailable on this macOS host; "
                                f"physical Windows proof remains with {row['ticket']}.")
                        if row["id"].startswith("FW"):
                            case["native_size"] = [460, 44] if row["id"] == "FW13" else [460, 640]
                        if row["id"] == "PIL01":
                            case["native_size"] = [120, 34]
                        if row["profile"] == "PILL":
                            case["pill_theme"] = "dark"
                            case["application_theme"] = theme
                        cases.append(case)
    return cases


def build_plan(matrix: Path) -> dict:
    source = matrix.read_bytes()
    rows = []
    previous_production = ""
    for line in source.decode("utf-8").splitlines():
        if not ROW_RE.match(line):
            continue
        row = _parse_row(line, previous_production)
        previous_production = row["production"]
        reference = REPO / row["reference_html"]
        if not reference.is_file():
            raise ValueError(f"{row['id']}: missing reference HTML {reference}")
        row["capture_adapter"], row["production_state"], _reason = _capture_adapter(row)
        row["cases"] = _cases(row)
        rows.append(row)
    if not rows:
        raise ValueError(f"no acceptance rows found in {matrix}")
    ids = [row["id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate acceptance row IDs")
    return {
        "schema": SCHEMA,
        "matrix_sha256": hashlib.sha256(source).hexdigest(),
        "rows": rows,
    }


def _shoot(page, path: Path) -> None:
    page.evaluate("document.fonts.ready")
    page.screenshot(path=str(path), full_page=False, animations="disabled", caret="initial")
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"missing capture: {path}")


def _apply_scale(page, text_scale: int) -> None:
    if text_scale != 100:
        page.evaluate("scale => { document.body.style.zoom = `${scale}%`; }", text_scale)


def _reference_shot(browser, row: dict, case: dict, path: Path) -> None:
    page = browser.new_page(
        viewport={"width": case["viewport"][0], "height": case["viewport"][1]},
        device_scale_factor=case["device_scale"],
    )
    try:
        page.emulate_media(color_scheme="dark" if case["theme"] in ("dark", "system") else "light")
        page.goto((REPO / row["reference_html"]).as_uri(), wait_until="load")
        page.evaluate("theme => { document.documentElement.dataset.theme = theme; }", case["theme"])
        _apply_scale(page, case["text_scale"])
        _shoot(page, path)
    finally:
        page.close()


def _first_run_shot(browser, row: dict, case: dict, path: Path) -> None:
    from flow.home import demo

    home, session = demo.build()
    page = None
    try:
        if sys.platform == "darwin":
            session.asr = demo.FakeParakeet("gpu")
            home.gpu_auto = "use"
        home.hotkeys.chord = demo.FakeChord("ctrl+cmd" if sys.platform == "darwin" else "ctrl+win")
        home.hotkeys.ask_chord = demo.FakeChord(
            "ctrl+opt+cmd" if sys.platform == "darwin" else "ctrl+alt+win")
        page = browser.new_page(
            viewport={"width": case["viewport"][0], "height": case["viewport"][1]},
            device_scale_factor=case["device_scale"],
        )
        page.emulate_media(color_scheme="dark" if case["theme"] in ("dark", "system") else "light")
        page.add_init_script(f"localStorage.setItem('flow-theme', {json.dumps(case['theme'])})")
        page.goto(home.url("start"), wait_until="load")
        page.wait_for_selector(".fr-body")
        page.evaluate("state => window.flowFirstRunCapture(state)", case["production_state"])
        _apply_scale(page, case["text_scale"])
        page.wait_for_timeout(200)
        _shoot(page, path)
    finally:
        if page is not None:
            page.close()
        home.close()


def _pair(reference_path: Path, production_path: Path, pair_path: Path) -> dict:
    from PIL import Image, ImageChops, ImageDraw, ImageStat

    with Image.open(reference_path) as reference_source, Image.open(production_path) as production_source:
        reference = reference_source.convert("RGB")
        production = production_source.convert("RGB")
        same_size = reference.size == production.size
        changed = None
        ratio = None
        mean_absolute = None
        if same_size:
            difference = ImageChops.difference(reference, production)
            pixels = difference.tobytes()
            changed = sum(1 for offset in range(0, len(pixels), 3) if any(pixels[offset:offset + 3]))
            ratio = changed / (reference.width * reference.height)
            mean_absolute = sum(ImageStat.Stat(difference).mean) / 3
        gap, header = 8, 32
        canvas = Image.new(
            "RGB",
            (reference.width + production.width + gap, max(reference.height, production.height) + header),
            "#E9E6E2",
        )
        draw = ImageDraw.Draw(canvas)
        draw.text((8, 10), "REFERENCE", fill="#24211C")
        draw.text((reference.width + gap + 8, 10), "REAL PRODUCTION", fill="#24211C")
        canvas.paste(reference, (0, header))
        canvas.paste(production, (reference.width + gap, header))
        canvas.save(pair_path)
    return {
        "reference_dimensions": list(reference.size),
        "production_dimensions": list(production.size),
        "changed_pixels": changed,
        "changed_ratio": ratio,
        "mean_absolute_channel_difference": mean_absolute,
    }


def _capture_case(browser, row: dict, case: dict) -> None:
    case_dir = Path(case["directory"])
    case_dir.mkdir(parents=True, exist_ok=True)
    reference_path = case_dir / "reference.png"
    production_path = case_dir / "production.png"
    pair_path = case_dir / "pair.png"
    try:
        _reference_shot(browser, row, case, reference_path)
        _first_run_shot(browser, row, case, production_path)
        comparison = _pair(reference_path, production_path, pair_path)
        case["comparison"] = comparison
        case["captured_pair"] = True
        if comparison["changed_pixels"] == 0:
            case["status"] = "unverified"
            case["reason"] = (
                "Pixels are identical, but independent visual review and real native "
                f"interaction proof remain required ({row['ticket']}).")
        else:
            case["status"] = "fail"
            case["reason"] = (
                f"Reference/production pixels differ ({comparison['changed_pixels']} changed "
                f"pixels, {comparison['changed_ratio']:.6%}); inspect pair.png ({row['ticket']})."
                if comparison["changed_pixels"] is not None else
                f"Capture dimensions differ; inspect pair.png ({row['ticket']}).")
    except Exception as exc:
        case["status"] = "fail"
        case["reason"] = f"capture/state exception: {type(exc).__name__}: {exc}"
        case["captured_pair"] = False


def run_plan(plan_path: Path, out: Path, selected_ids: list[str], argv: list[str],
             themes: list[str] | None = None, text_scales: list[int] | None = None,
             device_scales: list[int] | None = None) -> int:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if plan.get("schema") != SCHEMA:
        raise ValueError(f"unsupported capture plan schema: {plan.get('schema')!r}")
    selected = [row for row in plan["rows"] if not selected_ids or row["id"] in selected_ids]
    missing = sorted(set(selected_ids) - {row["id"] for row in selected})
    if missing:
        raise ValueError(f"acceptance rows absent from plan: {', '.join(missing)}")
    rows = []
    for row in selected:
        cases = [case for case in row["cases"]
                 if (not themes or case["theme"] in themes)
                 and (not text_scales or case["text_scale"] in text_scales)
                 and (not device_scales or case["device_scale"] in device_scales)]
        if cases:
            rows.append({**row, "cases": cases})
    if not rows:
        raise ValueError("no capture cases match the selected rows and variants")
    out.mkdir(parents=True, exist_ok=True)
    results = []
    capturable = []
    for row in rows:
        for planned in row["cases"]:
            case = dict(planned)
            case.update({
                "row_id": row["id"],
                "ticket": row["ticket"],
                "initial_status": planned["status"],
                "reference_html": row["reference_html"],
                "production": row["production"],
                "fixture_interaction": row["fixture_interaction"],
                "directory": str(out / row["id"] / planned["id"]),
                "reference_png": str(out / row["id"] / planned["id"] / "reference.png"),
                "production_png": str(out / row["id"] / planned["id"] / "production.png"),
                "pair_png": str(out / row["id"] / planned["id"] / "pair.png"),
                "captured_pair": False,
                "blocked": planned["capture_adapter"] is None,
                "production_fixture": {
                    "backend": "flow.home.demo.FakeSession",
                    "real_production": ["Home HTTP server", "API", "HTML", "CSS", "JavaScript"],
                    "controlled_state": planned["production_state"],
                    "not_proved": [
                        "physical microphone", "OS permissions", "native keys/buttons",
                        "agent/model execution", "native window lifecycle",
                    ],
                } if planned["capture_adapter"] == "browser-first-run" else None,
            })
            if planned["capture_adapter"] == "browser-first-run" and planned["production_state"] != Path(row["reference_html"]).stem:
                case["status"] = "fail"
                case["reason"] = (
                    f"production state exception: {planned['production_state']!r} does not "
                    f"match reference state {Path(row['reference_html']).stem!r}")
            elif planned["capture_adapter"] is not None:
                capturable.append((row, case))
            results.append(case)
    if capturable:
        try:
            from home_reel import _channel
            from playwright.sync_api import sync_playwright

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=_channel(), headless=True)
                try:
                    for row, case in capturable:
                        _capture_case(browser, row, case)
                finally:
                    browser.close()
        except Exception as exc:
            for _row, case in capturable:
                if not case["captured_pair"]:
                    case["status"] = "fail"
                    case["reason"] = f"browser preflight/capture exception: {type(exc).__name__}: {exc}"
    summary = {
        "captured_pairs": sum(case["captured_pair"] for case in results),
        "fail": sum(case["status"] == "fail" for case in results),
        "unverified": sum(case["status"] == "unverified" for case in results),
        "pass": sum(case["status"] == "pass" for case in results),
    }
    manifest = {
        "schema": "flow-visual-capture-run/v1",
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "command": shlex.join([sys.executable, str(Path(__file__).resolve()), *argv]),
        "plan": str(plan_path),
        "matrix_sha256": plan["matrix_sha256"],
        "selected_rows": [row["id"] for row in rows],
        "preflight": {
            "output_outside_repository": True,
            "browser": "installed Chrome/Edge selected by scripts/home_reel.py; launch required for executable cases",
            "tk_display": "PASS in external PREFLIGHT.md; no native acceptance inferred",
            "screen_recording": "FAIL: Terminal.app requires Screen & System Audio Recording and restart",
            "notification_center": "UNVERIFIED: separate grant required",
            "windows_native": "UNAVAILABLE on this macOS host" if sys.platform == "darwin" else "requires physical Windows verification",
            "physical_mouse_headset": "UNVERIFIED: no physical-device probe performed",
        },
        "summary": summary,
        "cases": results,
    }
    (out / "run-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["captured_pairs"] and not summary["fail"] and not summary["unverified"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--matrix", type=Path, help="external acceptance matrix used to create a plan")
    parser.add_argument("--plan", type=Path, required=True, help="external JSON capture plan")
    parser.add_argument("--out", type=Path, help="external capture-run output directory")
    parser.add_argument("--id", action="append", default=[], help="acceptance row to capture; repeatable")
    parser.add_argument("--theme", action="append", default=[], help="theme variant to capture; repeatable")
    parser.add_argument("--text-scale", action="append", type=int, default=[], help="text/zoom variant")
    parser.add_argument("--device-scale", action="append", type=int, default=[], help="backing-scale variant")
    args = parser.parse_args(argv)
    actual_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        plan_path = _outside_repo(args.plan)
        if args.matrix:
            if args.out:
                parser.error("--matrix creates a plan; do not also pass --out")
            plan = build_plan(args.matrix.expanduser().resolve())
            plan_path.parent.mkdir(parents=True, exist_ok=True)
            plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"{len(plan['rows'])} acceptance rows; {sum(len(r['cases']) for r in plan['rows'])} cases -> {plan_path}")
            return 0
        if not args.out:
            parser.error("--out is required when running an existing plan")
        return run_plan(plan_path, _outside_repo(args.out), args.id, actual_argv,
                        args.theme, args.text_scale, args.device_scale)
    except (OSError, ValueError) as exc:
        print(f"capture plan failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
