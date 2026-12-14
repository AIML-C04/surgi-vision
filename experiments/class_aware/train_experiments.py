from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path

import yaml
from ultralytics import YOLO

CONFIGS = [
    ("baseline", None),
    ("class_aware", "class_aware"),
    ("augmentation_only", "augmentation_only"),
    ("class_aware_augmented", "class_aware_augmented"),
]


def metric_value(obj, name, default=None):
    value = getattr(obj, name, default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-data", required=True, help="Original YOLO data.yaml")
    parser.add_argument("--generated-dir", default="runs/class_aware_data")
    parser.add_argument("--model", default="yolov8n.pt")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--device", default="0", help="GPU index, 'cpu', or 'mps'")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--project", default="runs/class_aware_results")
    args = parser.parse_args()

    source_yaml = Path(args.source_data).resolve()
    generated_root = Path(args.generated_dir).resolve()
    paths_file = generated_root / "generated_data_paths.json"
    if not paths_file.exists():
        raise FileNotFoundError(
            f"{paths_file} not found. Run build_experiment_data.py first."
        )
    generated = json.loads(paths_file.read_text(encoding="utf-8"))
    project = Path(args.project).resolve()
    project.mkdir(parents=True, exist_ok=True)
    summary = []

    for name, generated_key in CONFIGS:
        data_yaml = source_yaml if generated_key is None else Path(generated[generated_key])
        print(f"\n{'=' * 72}\nTraining configuration: {name}\nData: {data_yaml}\n")
        model = YOLO(args.model)
        start = time.perf_counter()
        train_result = model.train(
            data=str(data_yaml),
            epochs=args.epochs,
            imgsz=args.imgsz,
            batch=args.batch,
            device=args.device,
            seed=args.seed,
            deterministic=True,
            optimizer="SGD",
            momentum=0.937,
            lr0=0.01,
            cos_lr=True,
            weight_decay=0.0005,
            patience=15,
            project=str(project),
            name=name,
            exist_ok=True,
            plots=True,
            save=True,
            verbose=True,
        )
        training_seconds = time.perf_counter() - start

        best_weights = Path(model.trainer.best)
        if not best_weights.exists():
            raise FileNotFoundError(f"Best checkpoint not found: {best_weights}")

        test_model = YOLO(str(best_weights))
        test_metrics = test_model.val(
            data=str(data_yaml),
            split="test",
            imgsz=args.imgsz,
            batch=args.batch,
            device=args.device,
            plots=True,
            project=str(project),
            name=f"{name}_test",
            exist_ok=True,
        )

        box = test_metrics.box
        class_names = test_metrics.names
        per_class = {}
        maps = getattr(box, "maps", [])
        precisions = getattr(box, "p", [])
        recalls = getattr(box, "r", [])
        for class_id, class_name in class_names.items():
            per_class[str(class_name)] = {
                "AP50_95": float(maps[class_id]) if len(maps) > class_id else None,
                "precision": float(precisions[class_id]) if len(precisions) > class_id else None,
                "recall": float(recalls[class_id]) if len(recalls) > class_id else None,
            }

        row = {
            "configuration": name,
            "precision": metric_value(box, "mp"),
            "recall": metric_value(box, "mr"),
            "mAP50": metric_value(box, "map50"),
            "mAP50_95": metric_value(box, "map"),
            "training_seconds": training_seconds,
            "best_checkpoint": str(best_weights),
        }
        summary.append(row)
        (project / f"{name}_per_class_metrics.json").write_text(
            json.dumps(per_class, indent=2), encoding="utf-8"
        )
        print("TEST METRICS:", json.dumps(row, indent=2))

    with (project / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
        writer.writeheader()
        writer.writerows(summary)
    (project / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\nAll experiments complete. Summary: {project / 'summary.csv'}")


if __name__ == "__main__":
    main()
