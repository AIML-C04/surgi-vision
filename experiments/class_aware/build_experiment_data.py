from __future__ import annotations

import argparse
import csv
import random
import shutil
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import yaml

CLASS_NAMES = [
    "Grasper", "Bipolar", "Hook", "Scissors",
    "Clipper", "Irrigator", "Specimen bag",
]
RARE_CLASS_IDS = {3, 4, 5}


def resolve(root: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else (root / p).resolve()


def image_files(path: Path) -> list[Path]:
    if path.is_file() and path.suffix.lower() == ".txt":
        result = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                p = Path(line)
                result.append(p if p.is_absolute() else (path.parent / p).resolve())
        return result
    if not path.is_dir():
        raise FileNotFoundError(path)
    return sorted(p for p in path.rglob("*")
                  if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".bmp", ".webp"})


def label_for_image(image: Path) -> Path:
    parts = list(image.parts)
    if "images" in parts:
        idx = len(parts) - 1 - parts[::-1].index("images")
        parts[idx] = "labels"
        return Path(*parts).with_suffix(".txt")
    return image.with_suffix(".txt")


def read_labels(path: Path) -> tuple[list[str], set[int]]:
    if not path.exists():
        raise FileNotFoundError(f"Missing label file: {path}")
    rows, classes = [], set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 5:
            raise ValueError(f"Expected 5 YOLO values at {path}:{line_no}")
        cls = int(float(fields[0]))
        vals = [float(v) for v in fields[1:]]
        if cls not in range(7):
            raise ValueError(f"Class id {cls} outside 0..6 at {path}:{line_no}")
        if any(v < 0 or v > 1 for v in vals) or vals[2] <= 0 or vals[3] <= 0:
            raise ValueError(f"Invalid normalized box at {path}:{line_no}")
        rows.append(" ".join([str(cls)] + [f"{v:.6f}" for v in vals]))
        classes.add(cls)
    return rows, classes


def targeted_augment(image: np.ndarray, label_rows: list[str], rng: random.Random):
    """Photometric augmentation plus optional horizontal flip with bbox update."""
    out = image.copy()
    # Modest hue/saturation/value jitter (paper: hue 0.015, sat 0.7, value 0.4).
    hsv = cv2.cvtColor(out, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[..., 0] = (hsv[..., 0] + rng.uniform(-2.7, 2.7)) % 180
    hsv[..., 1] = np.clip(hsv[..., 1] * rng.uniform(0.65, 1.35), 0, 255)
    hsv[..., 2] = np.clip(hsv[..., 2] * rng.uniform(0.75, 1.25), 0, 255)
    out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)

    # Contrast attenuation approximating the manuscript's alpha in [0.6, 1.0].
    alpha = rng.uniform(0.6, 1.0)
    out = cv2.convertScaleAbs(out, alpha=alpha, beta=rng.uniform(-8, 8))

    # Low-opacity translucent haze is only a simple smoke-like visual perturbation.
    if rng.random() < 0.35:
        haze = np.full_like(out, 190)
        out = cv2.addWeighted(out, rng.uniform(0.78, 0.9), haze, 0.1, 0)

    rows = list(label_rows)
    if rng.random() < 0.5:
        out = cv2.flip(out, 1)
        flipped = []
        for row in rows:
            cls, xc, yc, bw, bh = row.split()
            flipped.append(f"{cls} {1.0 - float(xc):.6f} {yc} {bw} {bh}")
        rows = flipped
    return out, rows


def copy_or_augment(src: Path, src_label: Path, out_img: Path, out_label: Path,
                    do_aug: bool, rng: random.Random):
    image = cv2.imread(str(src))
    if image is None:
        raise RuntimeError(f"OpenCV could not read image: {src}")
    rows, classes = read_labels(src_label)
    if do_aug and (classes & RARE_CLASS_IDS):
        image, rows = targeted_augment(image, rows, rng)
        if not cv2.imwrite(str(out_img), image):
            raise RuntimeError(f"Could not write image: {out_img}")
        out_label.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
    else:
        shutil.copy2(src, out_img)
        shutil.copy2(src_label, out_label)
    return classes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", required=True, help="YOLO data.yaml with train/val/test")
    parser.add_argument("--output", default="runs/class_aware_data")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    np.random.seed(args.seed)
    yaml_path = Path(args.data).resolve()
    config = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    root = Path(config.get("path", yaml_path.parent))
    if not root.is_absolute():
        root = (yaml_path.parent / root).resolve()

    names = config.get("names")
    if isinstance(names, list):
        names = {i: n for i, n in enumerate(names)}
    if names and [str(names.get(i, names.get(str(i), ""))) for i in range(7)] != CLASS_NAMES:
        raise ValueError("data.yaml class names/order must match the seven SurgiVision classes.")

    train_images = image_files(resolve(root, str(config["train"])))
    if not train_images:
        raise ValueError("No training images found.")
    records, counts = [], Counter()
    for image in train_images:
        label = label_for_image(image)
        rows, classes = read_labels(label)
        for row in rows:
            counts[int(row.split()[0])] += 1
        records.append((image, label, classes))

    if not counts:
        raise ValueError("No bounding-box annotations found in training split.")
    n_max = max(counts.values())
    eps = 1e-6
    weights = []
    for _, _, classes in records:
        if classes:
            weight = max((counts[c] + eps) ** -0.5 for c in classes)
        else:
            weight = n_max ** -0.5
        weights.append(weight)
    probs = np.asarray(weights, dtype=np.float64)
    probs /= probs.sum()
    n = len(records)

    out_root = Path(args.output).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    # Save a transparent audit trail of the frequencies and per-frame probabilities.
    with (out_root / "training_frame_weights.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["image", "classes_present", "weight", "probability"])
        for (img, _, classes), weight, prob in zip(records, weights, probs):
            writer.writerow([str(img), ";".join(CLASS_NAMES[c] for c in sorted(classes)),
                             f"{weight:.10f}", f"{prob:.10f}"])

    (out_root / "training_class_counts.json").write_text(
        __import__("json").dumps({CLASS_NAMES[i]: counts[i] for i in range(7)}, indent=2),
        encoding="utf-8"
    )

    variants = {
        "class_aware": (rng.choices(range(n), weights=probs.tolist(), k=n), False),
        "augmentation_only": (list(range(n)), True),
        "class_aware_augmented": (rng.choices(range(n), weights=probs.tolist(), k=n), True),
    }

    generated_yaml = {}
    for variant, (indices, augment) in variants.items():
        variant_root = out_root / variant
        img_dir = variant_root / "images" / "train"
        lbl_dir = variant_root / "labels" / "train"
        img_dir.mkdir(parents=True, exist_ok=True)
        lbl_dir.mkdir(parents=True, exist_ok=True)

        manifest_path = variant_root / "sampling_manifest.csv"
        with manifest_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["generated_image", "source_image", "classes_present", "augmented"])
            for position, idx in enumerate(indices):
                src, src_label, classes = records[idx]
                suffix = src.suffix.lower() if src.suffix else ".jpg"
                stem = f"frame_{position:07d}"
                dst_img = img_dir / f"{stem}{suffix}"
                dst_lbl = lbl_dir / f"{stem}.txt"
                was_augmented = bool(augment and (classes & RARE_CLASS_IDS))
                copy_or_augment(src, src_label, dst_img, dst_lbl, augment, rng)
                writer.writerow([str(dst_img), str(src),
                                 ";".join(CLASS_NAMES[c] for c in sorted(classes)),
                                 was_augmented])

        data_out = dict(config)
        data_out["path"] = str(variant_root)
        data_out["train"] = str(img_dir)
        data_out["val"] = str(resolve(root, str(config["val"])))
        data_out["test"] = str(resolve(root, str(config["test"])))
        data_out["names"] = {i: CLASS_NAMES[i] for i in range(7)}
        yaml_out = variant_root / "data.yaml"
        yaml_out.write_text(yaml.safe_dump(data_out, sort_keys=False), encoding="utf-8")
        generated_yaml[variant] = str(yaml_out)

    (out_root / "generated_data_paths.json").write_text(
        __import__("json").dumps(generated_yaml, indent=2), encoding="utf-8"
    )
    print(f"Created three generated training sets under: {out_root}")
    print("Baseline uses the original source data.yaml.")
    print("ML-CAFW class counts:", {CLASS_NAMES[i]: counts[i] for i in range(7)})
    print("Training frames per generated set:", n)


if __name__ == "__main__":
    main()
