# SurgiVision AI — Class-aware YOLOv8 experiments

This is an **additive experiment module**. It does not overwrite or edit existing
SurgiVision files. Copy the `experiments/` folder into the repository root.

It implements the four configurations described in the Review 2 ablation plan:

1. `baseline`: original training set and uniform frame sampling.
2. `class_aware`: ML-CAFW frame resampling, using training labels only.
3. `augmentation_only`: original frame distribution with targeted photometric
   augmentation on frames containing Scissors, Clipper, or Irrigator.
4. `class_aware_augmented`: ML-CAFW resampling plus targeted augmentation.

## Important data requirement

The scripts expect a **YOLO-formatted dataset YAML** with `train`, `val`, and
`test` entries. Each image must have a matching YOLO label file. The YAML
must identify the seven classes in this exact order:

0 Grasper, 1 Bipolar, 2 Hook, 3 Scissors, 4 Clipper, 5 Irrigator,
6 Specimen bag.

The procedure-wise split must already be created and verified:
- Train: procedures 41, 42, 43
- Validation: procedure 44
- Test: procedure 45

These procedure IDs are the provisional split stated in the team's paper.
Do not use this split blindly: first confirm that all image paths and labels
exist and that class coverage is acceptable in each partition.

A typical YOLO dataset layout is:

```text
dataset/
  images/
    train/
    val/
    test/
  labels/
    train/
    val/
    test/
  data.yaml
```

`data.yaml` example:

```yaml
path: /absolute/path/to/dataset
train: images/train
val: images/val
test: images/test
names:
  0: Grasper
  1: Bipolar
  2: Hook
  3: Scissors
  4: Clipper
  5: Irrigator
  6: Specimen bag
```

If your dataset is currently in the original Cholec80-Boxes CSV/ROI format,
convert it to YOLO format and create the procedure split before running this
module. This module does not guess the schema of `ROI_Labels.csv`.

## Install

Use the same Python environment as the backend, or create a separate one:

```bash
pip install -r experiments/class_aware/requirements-experiments.txt
```

## Step 1 — Audit the dataset

```bash
python experiments/class_aware/audit_dataset.py --data path/to/data.yaml
```

This writes `dataset_audit.json` and prints frame/box counts by split and class.
Check for missing labels, malformed boxes, missing classes, and leakage before
training. Empty label files are valid background frames.

## Step 2 — Build experimental training sets

```bash
python experiments/class_aware/build_experiment_data.py \
  --data path/to/data.yaml \
  --output runs/class_aware_data \
  --seed 42
```

This creates generated training images/labels and one YAML per proposed
configuration. It does not modify the source dataset.

ML-CAFW follows the manuscript's rule:
- `N_c`: number of training bounding-box instances for class `c`.
- `O_k`: distinct classes present in frame `k`.
- `W(I_k) = max((N_c + epsilon)^(-1/2))` for classes in `O_k`.
- Background frames receive `1 / sqrt(N_max)`.
- Weights are normalized to sampling probabilities and sampled with replacement
  to preserve the original number of training frames.

The augmentation-only and combined variants apply photometric changes only to
frames containing the three underrepresented classes named in the paper.
Horizontal flips also transform YOLO box coordinates. The synthetic smoke
effect is a simple visual approximation for research ablation, not a validated
simulation of electrosurgical smoke.

## Step 3 — Train and evaluate all four configurations

```bash
python experiments/class_aware/train_experiments.py \
  --source-data path/to/data.yaml \
  --generated-dir runs/class_aware_data \
  --model yolov8n.pt \
  --epochs 50 \
  --imgsz 640 \
  --batch 16 \
  --device 0
```

Use `--device cpu` if no CUDA GPU is available (training will be much slower).
The script trains each configuration with the same model, image size, batch
size, optimizer, learning-rate schedule, epoch limit, and seed. It evaluates
the best checkpoint on the held-out `test` split and saves per-class metrics.

Outputs are written under `runs/class_aware_results/`:
- one Ultralytics run directory per configuration
- `summary.csv`
- `summary.json`
- `per_class_metrics.json`

## Interpretation

Do not claim that the method improved detection until the runs finish and the
test results support that conclusion. Compare:
- overall Precision and Recall
- mAP@0.50 and mAP@0.50:0.95
- per-class AP, especially Scissors, Clipper, and Irrigator
- training duration and measured inference latency

The manuscript's current reported numbers are draft results; reproduce them
before using them as verified results. The test procedure must not be used for
sampling weights, augmentation selection, or hyperparameter tuning.

## Notes

- This module uses offline resampling (materialized duplicate image files) so
  the sampling rule is explicit and reproducible without patching Ultralytics'
  internal dataloader.
- Generated datasets can be large. Ensure sufficient disk space.
- The scripts are experimental research tooling, not a clinically validated
  medical device.
