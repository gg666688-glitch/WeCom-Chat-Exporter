"""Offline checks of real export evidence; never interacts with the client."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from PIL import Image


def walk(messages):
    for message in messages:
        yield message
        yield from walk(message.get("children", []))


def external_header_bands(image, top=105):
    """Independent pixel check for this sample's green @WeChat + blue timestamp."""
    picture = image.convert("RGB")
    pixels = picture.load()
    active, bands = [], []
    for y in range(top, picture.height - 10):
        green = blue = 0
        for x in range(25, min(500, picture.width - 30)):
            r, g, b = pixels[x, y]
            if r < 100 and g > 110 and g > b + 30 and g > r + 40:
                green += 1
            if 90 < r < 205 and b > g + 6 and g > r + 4:
                blue += 1
        if green >= 4 and blue >= 4:
            if active and y - active[-1] > 4:
                if 6 <= active[-1] - active[0] <= 28:
                    bands.append([active[0], active[-1]])
                active = []
            active.append(y)
    if active and 6 <= active[-1] - active[0] <= 28:
        bands.append([active[0], active[-1]])
    return bands


def verify(folder: Path, visual=False):
    report = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    messages = list(walk(report["messages"]))
    result = {"export": str(folder), "outcome": report["outcome"], "counts": report["counts"],
              "issue_counts": dict(Counter(item["code"] for item in report["issues"])),
              "asset_checks": [], "header_checks": [], "image_correspondence": []}
    for message in messages:
        for asset in message["assets"]:
            row = {"message_id": message["id"], "kind": asset["kind"], "label": asset["label"], "status": asset["status"]}
            if asset["status"] == "success":
                path = folder / asset["path"]
                with path.open("rb") as stream:
                    row["hash_valid"] = hashlib.file_digest(stream, "sha256").hexdigest() == asset["sha256"]
                row["bytes"] = path.stat().st_size
                if asset["kind"] == "image":
                    with Image.open(path) as image:
                        row["dimensions"] = list(image.size)
                        image.verify()
                        row["decodes"] = True
                if path.suffix.lower() == ".pdf":
                    with path.open("rb") as stream:
                        row["pdf_signature"] = stream.read(5) == b"%PDF-"
                    row["native_filename_agrees"] = asset["label"] in message["text"]
            result["asset_checks"].append(row)
    pages = []
    for path in sorted((folder / "screenshots").glob("p*.png")):
        name = path.stem
        layout_path = folder / "evidence" / (name + "-layout.json")
        if not layout_path.exists():
            continue
        layout = json.loads(layout_path.read_text(encoding="utf-8"))
        with Image.open(path) as image:
            bands = external_header_bands(image)
        boundary = [band for band in bands if band[0] < 120 or band[-1] > image.height - 45]
        matched = [band for band in bands if any(abs((r["y"] + r["bottom"]) / 2 - sum(band) / 2) < 12 for r in layout["rows"])]
        missing = [band for band in bands if band not in matched and band not in boundary]
        result["header_checks"].append({"page": name, "pixel_bands": len(bands), "ocr_rows": len(layout["rows"]), "missing_bands": missing, "boundary_bands": boundary})
        pages.append((path, layout))
    if visual:
        import numpy as np
        loaded = [(path, layout, Image.open(path).convert("L")) for path, layout in pages]
        for message in messages:
            for asset in message["assets"]:
                if asset["status"] != "success" or asset["kind"] != "image":
                    continue
                with Image.open(folder / asset["path"]) as original:
                    original = original.convert("L")
                    scale = min(300 / original.width, 300 / original.height, 1)
                    size = (round(original.width * scale), round(original.height * scale))
                    template = np.asarray(original.resize((48, 64)), dtype=float).ravel()
                    template -= template.mean()
                    norm = np.linalg.norm(template)
                best = {"score": -1}
                expected_time = re.sub(r"\D", "", message["time"] or "")
                for path, layout, screenshot in loaded:
                    for row in layout["rows"]:
                        actual_time = re.sub(r"\D", "", row["time"])
                        if actual_time != expected_time:
                            continue
                        for y in range(round(row["bottom"]) + 3, round(row["bottom"]) + 30):
                            if y + size[1] > screenshot.height:
                                continue
                            for x in range(28, 34):
                                crop = screenshot.crop((x, y, x + size[0], y + size[1])).resize((48, 64))
                                values = np.asarray(crop, dtype=float).ravel()
                                values -= values.mean()
                                denominator = np.linalg.norm(values) * norm
                                score = float(np.dot(values, template) / denominator) if denominator else 0
                                if score > best["score"]:
                                    best = {"score": round(score, 4), "page": path.stem, "position": [x, y],
                                            "timestamp_agrees": True, "observed_time": row["time"]}
                    if best["score"] >= .97:
                        break
                result["image_correspondence"].append({"message_id": message["id"], "label": asset["label"], **best})
    result["all_saved_hashes_valid"] = all(row.get("hash_valid", True) for row in result["asset_checks"])
    result["pixel_header_misses"] = sum(len(row["missing_bands"]) for row in result["header_checks"])
    (folder / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--visual", action="store_true", help="Additional local NumPy image check; only developer validation")
    args = parser.parse_args()
    result = verify(args.folder, args.visual)
    summary = {key: value for key, value in result.items() if key not in ("asset_checks", "header_checks", "image_correspondence")}
    summary["image_matches"] = result["image_correspondence"]
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
