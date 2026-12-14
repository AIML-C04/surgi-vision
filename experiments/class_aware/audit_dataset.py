from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import yaml

CLASS_NAMES = [
    "Grasper", "Bipolar", "Hook", "Scissors",
    "Clipper", "Irrigator", "Specimen bag",
]


def resolve(root: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (root / p).resolve()


def label_for_image(image: Path) -> Path:
    parts = list(image.parts)
    if "images" in parts:
        idx = len(parts) - 1 - parts[::-1].index("images")
        parts[idx] = "labels"
        return Path(*parts).with_suffix(".txt")
    return image.with_suffix(".txt")


def image_files(path: Path) -> list[Path]:
    if path.is_file() and path.suffix.lower() == ".txt":
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                p = Path(line)
                rows.append(p if p.is_absolute() else (path.parent / p).resolve())
        return rows
    if path.is_dir():
        return sorted(p for p in path.rglob("*")
                      if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp", ".webp"})
    raise FileNotFoundError(f"Image source does not exist: {path}")


def inspect_split(name: str, source: str, root: Path) -> dict:
    images = image_files(resolve(root, source))
    counts = Counter()
    missing, malformed, invalid = [], [], []
    frames_with_class = Counter()
    total_boxes = 0

    for image in images:
        label = label_for_image(image)
        if not label.exists():
            missing.append(str(image))
            continue
        seen = set()
        for line_no, line in enumerate(label.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            fields = line.split()
            if len(fields) != 5:
                malformed.append(f"{label}:{line_no}")
                continue
            try:
                cls = int(float(fields[0]))
                coords = [float(v) for v in fields[1:]]
            except ValueError:
                malformed.append(f"{label}:{line_no}")
                continue
            if cls < 0 or cls >= len(CLASS_NAMES):
                invalid.append(f"{label}:{line_no}: class_id={cls}")
                continue
            if any(v < 0 or v > 1 for v in coords) or coords[2] <= 0 or coords[3] <= 0:
                invalid.append(f"{label}:{line_no}: coordinates={coords}")
                continue
            counts[cls] += 1
            total_boxes += 1
            seen.add(cls)
        for cls in seen:
            frames_with_class[cls] += 1

    return {
        "split": name,
        "frames": len(images),
        "boxes": total_boxes,
        "boxes_by_class": {CLASS_NAMES[i]: counts[i] for i in range(7)},
        "frames_with_class": {CLASS_NAMES[i]: frames_with_class[i] for i in range(7)},
        "missing_label_files": missing,
        "malformed_label_rows": malformed,
        "invalid_label_rows": invalid,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", required=True, help="YOLO data.yaml")
    parser.add_argument("--output", default="dataset_audit.json")
    args = parser.parse_args()

    yaml_path = Path(args.data).resolve()
    config = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    root = Path(config.get("path", yaml_path.parent))
    if not root.is_absolute():
        root = (yaml_path.parent / root).resolve()

    report = {"data_yaml": str(yaml_path), "splits": []}
    for split in ("train", "val", "test"):
        if split not in config:
            raise ValueError(f"'{split}' entry is required in data.yaml")
        report["splits"].append(inspect_split(split, str(config[split]), root))

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    for item in report["splits"]:
        print(f"\n{item['split'].upper()}: {item['frames']} frames, {item['boxes']} boxes")
        for cls, count in item["boxes_by_class"].items():
            print(f"  {cls:14s} {count:6d} boxes")
        print("  missing labels:", len(item["missing_label_files"]))
        print("  malformed rows:", len(item["malformed_label_rows"]))
        print("  invalid rows:", len(item["invalid_label_rows"]))
    print(f"\nAudit saved to: {out.resolve()}")


if __name__ == "__main__":
    main()
