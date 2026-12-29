## @file cv_levels.py
#  @brief Train, run inference with, and evaluate the 5-channel CNN that counts building floors from street crops.
#
#  Reads data/heights/REGION/cv_crops/manifest.jsonl and writes model checkpoints, predictions and evaluation metrics.

"""GPU-trained Computer Vision model to count building levels/storeys from street-level KartaView photos.

Builds a 5-channel leak-free tensor per facade crop:
  - Ch 0..2: ImageNet-normalized RGB (384x256 HxW)
  - Ch 3:    target_mask (smooth horizontal Gaussian mask over [az_lo, az_hi])
  - Ch 4:    z_rel_map (exact rectilinear height above building ground, scaled /50 m)

Plus a 3-float geometric vector fused into the multi-task head:
  - Heteroscedastic Laplace NLL on log1p(gt_levels)
  - SmoothL1 auxiliary loss on log1p(gt_height)
  - 8-class CrossEntropy auxiliary loss on floor buckets

CLI subcommands:
  train --region singapore --arch convnext_tiny --epochs 20 --batch-size 24 --out ...
  infer --region singapore --models ckpt1.pt [ckpt2.pt ...] --out ...
  eval  --region singapore --preds ...
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import pathlib
import random
import sys
import time
from collections import defaultdict
from typing import Any

import numpy as np
from PIL import Image
from scipy.stats import spearmanr
from tqdm import tqdm

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
import torchvision.models as tv_models
from torchvision.transforms import ColorJitter


# ---------------------------------------------------------------------------
# Constants & Defaults
# ---------------------------------------------------------------------------

ROOT = pathlib.Path(__file__).resolve().parent.parent

IMG_W = 256
IMG_H = 384

DEFAULT_HFOV_DEG = 48.0
DEFAULT_ELEV_MIN_DEG = -6.0
DEFAULT_ELEV_MAX_DEG = 46.0

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)

GT_SOURCES = ("hdb", "osm_levels")
SPLITS = ("train", "val", "test")
MIN_GT_LEVELS = 1.0
MAX_GT_LEVELS = 75.0
MIN_GT_HEIGHT = 1.0
MAX_GT_HEIGHT = 350.0

BUCKET_NAMES = ("1", "2", "3-4", "5-8", "9-12", "13-18", "19-25", "26+")
# Upper thresholds separating the 8 buckets: <1.5, <2.5, <4.5, <8.5, <12.5, <18.5, <25.5, >=25.5
BUCKET_UPPER = (1.5, 2.5, 4.5, 8.5, 12.5, 18.5, 25.5)
NUM_BUCKETS = len(BUCKET_NAMES)

DEFAULT_TIER_THRESHOLDS = {
    "high_max_sigma": 0.14,
    "medium_max_sigma": 0.28,
}


# ---------------------------------------------------------------------------
# Helpers: Numerics, Buckets, and Leak-Free Geometric Channels
# ---------------------------------------------------------------------------

def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def level_to_bucket(levels: float) -> int:
    for idx, bound in enumerate(BUCKET_UPPER):
        if levels < bound:
            return idx
    return NUM_BUCKETS - 1


def compute_target_mask(
    az_lo: float,
    az_hi: float,
    width: int = IMG_W,
    height: int = IMG_H,
    hfov_deg: float = DEFAULT_HFOV_DEG,
) -> np.ndarray:
    """Compute smooth horizontal target mask in [0, 1], shape (H, W).

    Columns with azimuth in [az_lo, az_hi] receive 1.0; outside decays smoothly
    as exp(-0.5 * (dist_rad / 0.04)^2).
    """
    lo, hi = (az_lo, az_hi) if az_lo <= az_hi else (az_hi, az_lo)
    hfov_rad = math.radians(max(1.0, min(170.0, hfov_deg)))
    fx = (width / 2.0) / math.tan(0.5 * hfov_rad)
    # Pixel-center offsets ensure exact symmetry under horizontal flip
    cols = (np.arange(width, dtype=np.float32) + 0.5) - (width / 2.0)
    az_col = np.arctan(cols / fx)
    dist_rad = np.where(
        az_col < lo,
        lo - az_col,
        np.where(az_col > hi, az_col - hi, 0.0),
    )
    mask_1d = np.exp(-0.5 * (dist_rad / 0.04) ** 2).astype(np.float32)
    return np.broadcast_to(mask_1d[None, :], (height, width))


def compute_z_rel_map(
    dist: float,
    zc: float,
    zq: float,
    width: int = IMG_W,
    height: int = IMG_H,
    elev_min_deg: float = DEFAULT_ELEV_MIN_DEG,
    elev_max_deg: float = DEFAULT_ELEV_MAX_DEG,
    projection: str = "rectilinear",
) -> np.ndarray:
    """Compute physical height above building base at each pixel row, scaled /50 m.

    Supports:
      - "tilt_shift": zero-pitch asymmetric rectilinear projection where
        v(row) is linear in [tan(elev_max), tan(elev_min)] and
        z_rel(row) = (zc + dist * v(row) - zq) / 50.0 is exact across fronto-parallel facades.
      - "rectilinear": pitched rectilinear projection matching street_ruler.py.
    """
    e_min = math.radians(elev_min_deg)
    e_max = math.radians(elev_max_deg)
    s = max(float(dist), 1.0)
    rows = np.arange(height, dtype=np.float32)

    if projection == "tilt_shift":
        v_top = math.tan(e_max)
        v_bot = math.tan(e_min)
        v = v_top - ((rows + 0.5) / float(height)) * (v_top - v_bot)
        z_rel_1d = ((zc + s * v - zq) / 50.0).astype(np.float32)
    else:
        p0 = 0.5 * (e_min + e_max)
        half_span = max(0.5 * (e_max - e_min), 1e-3)
        f = (height / 2.0) / math.tan(half_span)
        elev = p0 + np.arctan((height / 2.0 - rows) / f)
        elev = np.clip(elev, -1.48, 1.48)
        z_rel_1d = ((zc + s * np.tan(elev) - zq) / 50.0).astype(np.float32)

    z_rel_1d = np.clip(z_rel_1d, -0.5, 4.0)
    return np.broadcast_to(z_rel_1d[:, None], (height, width))


def compute_geo_vec(dist: float, zc: float, zq: float, az_lo: float, az_hi: float) -> np.ndarray:
    """Return the 3-float geometric vector fed into the regression head."""
    span = abs(az_hi - az_lo)
    return np.array(
        [
            math.log(max(float(dist), 5.0)) / 5.0,
            (float(zc) - float(zq)) / 10.0,
            min(float(span), 1.5),
        ],
        dtype=np.float32,
    )


def set_seed(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def resolve_device(device_arg: str) -> torch.device:
    if device_arg == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device(device_arg)


def default_manifest_path(region: str) -> pathlib.Path:
    return ROOT / "data" / "heights" / region / "cv_crops" / "manifest.jsonl"


# ---------------------------------------------------------------------------
# Manifest Loading & Strict Stratified 2 km x 2 km Spatial-Block Splitting
# ---------------------------------------------------------------------------

def load_manifest(manifest_path: pathlib.Path, verify_files: bool = True) -> list[dict[str, Any]]:
    """Load crops from manifest.jsonl, resolving crop paths relative to manifest dir."""
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    crops_dir = manifest_path.parent
    records: list[dict[str, Any]] = []
    missing_files = 0
    bad_lines = 0

    with manifest_path.open("r", encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                bad_lines += 1
                continue

            crop_rel = rec.get("crop")
            bid = rec.get("id")
            if not crop_rel or bid is None:
                bad_lines += 1
                continue

            crop_abs = crops_dir / crop_rel
            if verify_files and not crop_abs.exists():
                missing_files += 1
                continue

            dist = _safe_float(rec.get("dist"))
            zq = _safe_float(rec.get("zq"))
            zc = _safe_float(rec.get("zc"))
            az_lo = _safe_float(rec.get("az_lo"))
            az_hi = _safe_float(rec.get("az_hi"))
            if dist is None or zq is None or zc is None:
                bad_lines += 1
                continue

            az_lo = -0.2 if az_lo is None else az_lo
            az_hi = 0.2 if az_hi is None else az_hi

            gt_levels = _safe_float(rec.get("gt_levels"))
            gt_height = _safe_float(rec.get("gt_height"))
            if gt_height is not None and not (MIN_GT_HEIGHT <= gt_height <= MAX_GT_HEIGHT):
                gt_height = None

            hfov_deg = _safe_float(rec.get("hfov_deg"))
            elev_min_deg = _safe_float(rec.get("elev_min_deg"))
            elev_max_deg = _safe_float(rec.get("elev_max_deg"))

            records.append(
                {
                    "crop": str(crop_rel),
                    "crop_path": str(crop_abs),
                    "id": str(bid),
                    "photo": str(rec.get("photo", "")),
                    "dist": dist,
                    "zq": zq,
                    "zc": zc,
                    "az_lo": az_lo,
                    "az_hi": az_hi,
                    "e": _safe_float(rec.get("e")),
                    "n": _safe_float(rec.get("n")),
                    "src": str(rec.get("src") or "unknown"),
                    "kind": str(rec.get("kind") or ""),
                    "area": _safe_float(rec.get("area")),
                    "gt_levels": gt_levels,
                    "gt_height": gt_height,
                    "thin": bool(rec.get("thin")),
                    "hfov_deg": DEFAULT_HFOV_DEG if hfov_deg is None else hfov_deg,
                    "elev_min_deg": DEFAULT_ELEV_MIN_DEG if elev_min_deg is None else elev_min_deg,
                    "elev_max_deg": DEFAULT_ELEV_MAX_DEG if elev_max_deg is None else elev_max_deg,
                    "projection": str(rec.get("projection") or "rectilinear"),
                }
            )

    if bad_lines:
        print(f"[manifest] Skipped {bad_lines} malformed rows in {manifest_path}", file=sys.stderr)
    if missing_files:
        print(f"[manifest] Skipped {missing_files} rows with missing crop images", file=sys.stderr)

    return records


def is_valid_gt_record(rec: dict[str, Any]) -> bool:
    lv = rec.get("gt_levels")
    return (
        rec.get("src") in GT_SOURCES
        and not rec.get("thin")
        and lv is not None
        and MIN_GT_LEVELS <= lv <= MAX_GT_LEVELS
        and rec.get("e") is not None
        and rec.get("n") is not None
    )


def _block_of(rec: dict[str, Any], block_size: float) -> tuple[int, int]:
    return int(rec["e"] // block_size), int(rec["n"] // block_size)


def assign_spatial_splits(
    records: list[dict[str, Any]],
    block_size: float = 2000.0,
    seed: int = 42,
    train_frac: float = 0.70,
    val_frac: float = 0.15,
    frozen: dict[str, Any] | None = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Assign GT buildings to train / val / test by 2 km x 2 km SVY21 block.

    A new split puts 70/15/15% of the blocks in each part. Of many seeded shuffles it keeps the one whose
    parts best match 70/15/15% of the buildings overall and within every floor bucket.

    The result depends on the manifest contents, so a split recomputed after the manifest grew can move
    training blocks into test. Pass a saved split_meta as `frozen` to reuse its blocks; buildings in blocks
    it does not list are left out.

    Returns:
      bid_to_split: mapping building_id -> 'train' | 'val' | 'test'
      split_meta:   serializable dict describing blocks & counts
    """
    if frozen is not None:
        seed, block_size = frozen["seed"], frozen["block_size"]

    # One entry per valid GT building
    bld_info: dict[str, tuple[tuple[int, int], int]] = {}
    for rec in records:
        if is_valid_gt_record(rec) and rec["id"] not in bld_info:
            bld_info[rec["id"]] = (_block_of(rec, block_size), level_to_bucket(rec["gt_levels"]))
    if not bld_info:
        raise ValueError("No valid ground-truth buildings found (src in hdb/osm_levels, 1<=gt_levels<=75).")

    block_split: dict[tuple[int, int], str] = {}
    if frozen is not None:
        for sp in SPLITS:
            block_split.update({(int(b[0]), int(b[1])): sp for b in frozen[f"{sp}_blocks"]})
    else:
        blocks = sorted({blk for blk, _ in bld_info.values()})
        n = len(blocks)
        if n < 3:
            raise ValueError(f"Need at least 3 spatial blocks for train/val/test, found {n}.")
        row = {blk: i for i, blk in enumerate(blocks)}
        # Buildings per block: one column per floor bucket, plus the total (counted as heavily as all buckets)
        counts = np.zeros((n, NUM_BUCKETS + 1))
        for blk, bucket in bld_info.values():
            counts[row[blk], bucket] += 1.0
        counts[:, -1] = counts[:, :-1].sum(axis=1)
        share = counts / np.maximum(counts.sum(axis=0), 1.0)
        col_w = np.ones(NUM_BUCKETS + 1)
        col_w[-1] = NUM_BUCKETS

        n_val = max(1, round(val_frac * n))
        n_test = max(1, round((1.0 - train_frac - val_frac) * n))
        rng = np.random.default_rng(seed)
        best_cost, best = float("inf"), None
        for _ in range(5000):
            perm = rng.permutation(n)
            test_i, val_i = perm[:n_test], perm[n_test : n_test + n_val]
            cost = float(
                (col_w * np.abs(share[test_i].sum(axis=0) - (1.0 - train_frac - val_frac))).sum()
                + (col_w * np.abs(share[val_i].sum(axis=0) - val_frac)).sum()
            )
            if cost < best_cost:
                best_cost, best = cost, (set(test_i.tolist()), set(val_i.tolist()))
        for i, blk in enumerate(blocks):
            block_split[blk] = "test" if i in best[0] else "val" if i in best[1] else "train"

    bid_to_split = {bid: block_split[blk] for bid, (blk, _) in bld_info.items() if blk in block_split}
    split_blocks = {sp: [list(b) for b, s in sorted(block_split.items()) if s == sp] for sp in SPLITS}
    split_meta = {
        "seed": seed,
        "block_size": block_size,
        "n_blocks_total": len(block_split),
        "n_blocks": {sp: len(split_blocks[sp]) for sp in SPLITS},
        "n_buildings": {sp: sum(s == sp for s in bid_to_split.values()) for sp in SPLITS},
        **{f"{sp}_blocks": split_blocks[sp] for sp in SPLITS},
    }
    return bid_to_split, split_meta


def common_split(metas: list[dict[str, Any]]) -> dict[str, Any]:
    """Blocks that every ensembled model put in the same part, so its test blocks are unseen by all of them."""
    if len({m["block_size"] for m in metas}) > 1:
        raise ValueError("Checkpoints were trained with different --block-size values and cannot be ensembled.")
    out: dict[str, Any] = {"seed": metas[0]["seed"], "block_size": metas[0]["block_size"]}
    for sp in SPLITS:
        shared = set.intersection(*({tuple(b) for b in m[f"{sp}_blocks"]} for m in metas))
        out[f"{sp}_blocks"] = [list(b) for b in sorted(shared)]
    return out


# ---------------------------------------------------------------------------
# Dataset (5-Channel Leak-Free Tensor + Geometric Vector)
# ---------------------------------------------------------------------------

class FacadeCropDataset(Dataset):
    """PyTorch Dataset returning 5-channel leak-free facade tensors and targets."""

    def __init__(
        self,
        records: list[dict[str, Any]],
        train: bool = False,
        bucket_weights: list[float] | None = None,
        hflip: bool = False,
    ) -> None:
        self.records = records
        self.train = train
        self.bucket_weights = bucket_weights
        self.force_hflip = hflip
        self.color_jitter = (
            ColorJitter(brightness=0.25, contrast=0.25, saturation=0.25, hue=0.04)
            if train
            else None
        )

    def __len__(self) -> int:
        return len(self.records)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        rec = self.records[idx]

        with Image.open(rec["crop_path"]) as im:
            img = im.convert("RGB")
            if img.size != (IMG_W, IMG_H):
                img = img.resize((IMG_W, IMG_H), Image.BILINEAR)

        az_lo = rec["az_lo"]
        az_hi = rec["az_hi"]

        do_flip = self.force_hflip or (self.train and random.random() < 0.5)
        if do_flip:
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
            az_lo, az_hi = -az_hi, -az_lo

        if self.color_jitter is not None:
            img = self.color_jitter(img)

        rgb = np.asarray(img, dtype=np.float32) * (1.0 / 255.0)  # (H, W, 3)

        if self.train and random.random() < 0.5:
            noise_std = random.uniform(0.005, 0.025)
            rgb = rgb + np.random.normal(0.0, noise_std, size=rgb.shape).astype(np.float32)
            np.clip(rgb, 0.0, 1.0, out=rgb)

        # Pack 5-channel tensor (5, H, W)
        x = np.empty((5, IMG_H, IMG_W), dtype=np.float32)
        rgb_chw = np.transpose(rgb, (2, 0, 1))
        x[0:3] = (rgb_chw - IMAGENET_MEAN) / IMAGENET_STD
        x[3] = compute_target_mask(
            az_lo=az_lo,
            az_hi=az_hi,
            width=IMG_W,
            height=IMG_H,
            hfov_deg=rec["hfov_deg"],
        )
        x[4] = compute_z_rel_map(
            dist=rec["dist"],
            zc=rec["zc"],
            zq=rec["zq"],
            width=IMG_W,
            height=IMG_H,
            elev_min_deg=rec["elev_min_deg"],
            elev_max_deg=rec["elev_max_deg"],
            projection=rec.get("projection", "rectilinear"),
        )

        geo = compute_geo_vec(
            dist=rec["dist"],
            zc=rec["zc"],
            zq=rec["zq"],
            az_lo=az_lo,
            az_hi=az_hi,
        )

        gt_lv = rec.get("gt_levels")
        has_levels = gt_lv is not None and MIN_GT_LEVELS <= gt_lv <= MAX_GT_LEVELS
        y_log_levels = math.log1p(gt_lv) if has_levels else 0.0
        bucket = level_to_bucket(gt_lv) if has_levels else 0

        gt_h = rec.get("gt_height")
        has_height = gt_h is not None and MIN_GT_HEIGHT <= gt_h <= MAX_GT_HEIGHT
        y_log_height = math.log1p(gt_h) if has_height else 0.0

        weight = (
            float(self.bucket_weights[bucket])
            if (self.bucket_weights is not None and has_levels)
            else 1.0
        )

        return {
            "x": torch.from_numpy(x),
            "geo": torch.from_numpy(geo),
            "y_log_levels": torch.tensor(y_log_levels, dtype=torch.float32),
            "has_levels": torch.tensor(has_levels, dtype=torch.bool),
            "y_log_height": torch.tensor(y_log_height, dtype=torch.float32),
            "has_height": torch.tensor(has_height, dtype=torch.bool),
            "bucket": torch.tensor(bucket, dtype=torch.long),
            "weight": torch.tensor(weight, dtype=torch.float32),
            "idx": idx,
        }


# ---------------------------------------------------------------------------
# Model Architecture (LevelCounterNet)
# ---------------------------------------------------------------------------

def _expand_first_conv(conv: nn.Conv2d, in_channels: int = 5) -> nn.Conv2d:
    """Adapt a 3-channel Conv2d to 5 channels: preserve RGB weights, zero-init ch 3..4."""
    new_conv = nn.Conv2d(
        in_channels=in_channels,
        out_channels=conv.out_channels,
        kernel_size=conv.kernel_size,
        stride=conv.stride,
        padding=conv.padding,
        dilation=conv.dilation,
        groups=conv.groups,
        bias=(conv.bias is not None),
        padding_mode=conv.padding_mode,
    )
    with torch.no_grad():
        new_conv.weight[:, :3].copy_(conv.weight)
        new_conv.weight[:, 3:].zero_()
        if conv.bias is not None and new_conv.bias is not None:
            new_conv.bias.copy_(conv.bias)
    return new_conv


class LevelCounterNet(nn.Module):
    """5-channel facade CNN + geometric MLP with heteroscedastic multi-task heads."""

    def __init__(
        self,
        arch: str = "convnext_tiny",
        pretrained: bool = True,
        dropout: float = 0.2,
        geo_dim: int = 3,
        num_buckets: int = NUM_BUCKETS,
        in_channels: int = 5,
    ) -> None:
        super().__init__()
        self.arch = arch

        if arch == "convnext_tiny":
            weights = tv_models.ConvNeXt_Tiny_Weights.DEFAULT if pretrained else None
            backbone = tv_models.convnext_tiny(weights=weights)
            backbone.features[0][0] = _expand_first_conv(backbone.features[0][0], in_channels)
            feat_dim = backbone.classifier[2].in_features
            backbone.classifier[2] = nn.Identity()
            self.backbone = backbone
        elif arch == "resnet34":
            weights = tv_models.ResNet34_Weights.DEFAULT if pretrained else None
            backbone = tv_models.resnet34(weights=weights)
            backbone.conv1 = _expand_first_conv(backbone.conv1, in_channels)
            feat_dim = backbone.fc.in_features
            backbone.fc = nn.Identity()
            self.backbone = backbone
        else:
            raise ValueError(f"Unsupported architecture '{arch}'. Choose 'convnext_tiny' or 'resnet34'.")

        self.geo_mlp = nn.Sequential(
            nn.Linear(geo_dim, 32),
            nn.LayerNorm(32),
            nn.GELU(),
            nn.Linear(32, 32),
            nn.GELU(),
        )

        self.fusion = nn.Sequential(
            nn.Linear(feat_dim + 32, 256),
            nn.LayerNorm(256),
            nn.GELU(),
            nn.Dropout(dropout),
        )

        # Multi-task heads
        self.head_levels = nn.Linear(256, 2)  # [log_levels_mu, log_levels_log_b]
        self.head_height = nn.Linear(256, 1)  # [log_height_mu]
        self.head_bucket = nn.Linear(256, num_buckets)

        # Stable initialization around typical mid-rise Singapore buildings (~6-7 floors, ~20 m)
        nn.init.constant_(self.head_levels.bias[0], 2.0)
        nn.init.constant_(self.head_levels.bias[1], -0.5)
        nn.init.constant_(self.head_height.bias, 3.0)

    def forward(self, x: torch.Tensor, geo: torch.Tensor) -> dict[str, torch.Tensor]:
        img_feat = self.backbone(x)
        geo_feat = self.geo_mlp(geo)
        fused = self.fusion(torch.cat([img_feat, geo_feat], dim=1))

        lv_out = self.head_levels(fused)
        log_levels_mu = lv_out[:, 0]
        log_levels_log_b = lv_out[:, 1]
        log_height_mu = self.head_height(fused).squeeze(-1)
        bucket_logits = self.head_bucket(fused)

        return {
            "log_levels_mu": log_levels_mu,
            "log_levels_log_b": log_levels_log_b,
            "log_height_mu": log_height_mu,
            "bucket_logits": bucket_logits,
        }


def compute_bucket_weights(records: list[dict[str, Any]], max_weight: float = 4.0) -> list[float]:
    """Inverse-frequency bucket sample weights capped at max_weight (default 4.0)."""
    counts = np.zeros(NUM_BUCKETS, dtype=np.float64)
    for rec in records:
        lv = rec.get("gt_levels")
        if lv is not None and MIN_GT_LEVELS <= lv <= MAX_GT_LEVELS:
            counts[level_to_bucket(lv)] += 1.0

    active = counts > 0
    if not np.any(active):
        return [1.0] * NUM_BUCKETS

    mean_count = float(counts[active].mean())
    weights = np.ones(NUM_BUCKETS, dtype=np.float64)
    for k in range(NUM_BUCKETS):
        if counts[k] > 0:
            weights[k] = min(max_weight, mean_count / counts[k])
    return [float(w) for w in weights]


def multitask_loss(
    out: dict[str, torch.Tensor],
    batch: dict[str, torch.Tensor],
    w_height: float = 0.5,
    w_bucket: float = 0.25,
) -> tuple[torch.Tensor, dict[str, float]]:
    """Compute sample-weighted heteroscedastic Laplace NLL + height Huber + bucket CE."""
    mu = out["log_levels_mu"]
    log_b = out["log_levels_log_b"].clamp(min=-10.0, max=6.0)
    b = F.softplus(log_b) + 0.03

    y_lv = batch["y_log_levels"]
    weights = batch["weight"]
    w_sum = weights.sum().clamp_min(1e-6)

    # 1. Heteroscedastic Laplace NLL on log1p(gt_levels)
    laplace_per = torch.abs(y_lv - mu) / b + torch.log(b)
    loss_levels = (laplace_per * weights).sum() / w_sum

    # 2. Auxiliary SmoothL1/Huber loss on log1p(gt_height) where available
    has_h = batch["has_height"]
    if has_h.any():
        h_per = F.smooth_l1_loss(
            out["log_height_mu"][has_h],
            batch["y_log_height"][has_h],
            beta=0.15,
            reduction="none",
        )
        h_w = weights[has_h]
        loss_height = (h_per * h_w).sum() / h_w.sum().clamp_min(1e-6)
    else:
        loss_height = mu.new_zeros(())

    # 3. Auxiliary 8-class CrossEntropy on floor buckets
    ce_per = F.cross_entropy(out["bucket_logits"], batch["bucket"], reduction="none")
    loss_bucket = (ce_per * weights).sum() / w_sum

    total = loss_levels + w_height * loss_height + w_bucket * loss_bucket
    parts = {
        "total": float(total.detach().item()),
        "laplace": float(loss_levels.detach().item()),
        "height": float(loss_height.detach().item()),
        "bucket": float(loss_bucket.detach().item()),
    }
    return total, parts


# ---------------------------------------------------------------------------
# Batched Inference, Inverse-Variance Aggregation, Calibration & Metrics
# ---------------------------------------------------------------------------

@torch.no_grad()
def predict_crops_single_model(
    model: LevelCounterNet,
    records: list[dict[str, Any]],
    device: torch.device,
    batch_size: int = 48,
    workers: int = 4,
    tta: bool = False,
    desc: str | None = None,
    loader: DataLoader | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Run batched GPU inference over records.

    Pass `loader` (unshuffled, over the same records) to keep its workers alive between calls; it cannot be used with tta.
    Returns (mu, b, h_mu) each of shape (len(records),), float64.
    """
    if loader is not None and tta:
        raise ValueError("loader and tta cannot be combined: TTA needs its own flipped dataset.")
    model.eval()
    n = len(records)
    if n == 0:
        empty = np.zeros(0, dtype=np.float64)
        return empty, empty, empty

    use_amp = device.type == "cuda"
    pin_mem = device.type == "cuda"

    def _run_pass(hflip: bool, pass_desc: str | None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        crops = loader or DataLoader(
            FacadeCropDataset(records, train=False, hflip=hflip),
            batch_size=batch_size,
            shuffle=False,
            num_workers=workers,
            pin_memory=pin_mem,
            persistent_workers=False,
        )
        mu_arr = np.empty(n, dtype=np.float64)
        b_arr = np.empty(n, dtype=np.float64)
        h_arr = np.empty(n, dtype=np.float64)

        it = tqdm(crops, desc=pass_desc, leave=False, dynamic_ncols=True) if pass_desc else crops
        for batch in it:
            x = batch["x"].to(device, non_blocking=pin_mem)
            geo = batch["geo"].to(device, non_blocking=pin_mem)
            idxs = batch["idx"].numpy()

            amp_ctx = torch.amp.autocast("cuda", enabled=True) if use_amp else contextlib.nullcontext()
            with amp_ctx:
                out = model(x, geo)

            mu_val = out["log_levels_mu"].float().cpu().numpy()
            b_val = (F.softplus(out["log_levels_log_b"].float().clamp(-10.0, 6.0)) + 0.03).cpu().numpy()
            h_val = out["log_height_mu"].float().cpu().numpy()

            mu_arr[idxs] = mu_val
            b_arr[idxs] = b_val
            h_arr[idxs] = h_val

        return mu_arr, b_arr, h_arr

    mu, b, h_mu = _run_pass(hflip=False, pass_desc=desc)
    if tta:
        mu_f, b_f, h_f = _run_pass(hflip=True, pass_desc=f"{desc} (TTA)" if desc else None)
        w1 = 1.0 / (b ** 2 + 1e-4)
        w2 = 1.0 / (b_f ** 2 + 1e-4)
        w_sum = w1 + w2
        mu_comb = (w1 * mu + w2 * mu_f) / w_sum
        b_ale_sq = (w1 * (b ** 2) + w2 * (b_f ** 2)) / w_sum
        b_epi_sq = (w1 * (mu - mu_comb) ** 2 + w2 * (mu_f - mu_comb) ** 2) / w_sum
        b = np.sqrt(b_ale_sq + b_epi_sq)
        h_mu = (w1 * h_mu + w2 * h_f) / w_sum
        mu = mu_comb

    return mu, b, h_mu


def ensemble_view_predictions(
    per_model_outputs: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Combine per-crop predictions across 1+ models via inverse-variance weighting + epistemic variance."""
    if len(per_model_outputs) == 1:
        return per_model_outputs[0]

    mus = np.stack([o[0] for o in per_model_outputs], axis=0)  # (M, N)
    bs = np.stack([o[1] for o in per_model_outputs], axis=0)   # (M, N)
    hs = np.stack([o[2] for o in per_model_outputs], axis=0)   # (M, N)

    ws = 1.0 / (bs ** 2 + 1e-4)
    w_sum = ws.sum(axis=0)
    mu_comb = (ws * mus).sum(axis=0) / w_sum
    h_comb = (ws * hs).sum(axis=0) / w_sum

    ale_sq = (ws * (bs ** 2)).sum(axis=0) / w_sum
    epi_sq = (ws * ((mus - mu_comb[None, :]) ** 2)).sum(axis=0) / w_sum
    b_comb = np.sqrt(ale_sq + epi_sq)
    return mu_comb, b_comb, h_comb


def assign_conf_tier(sigma_log: float, thresholds: dict[str, float]) -> str:
    if sigma_log <= thresholds["high_max_sigma"]:
        return "high"
    if sigma_log <= thresholds["medium_max_sigma"]:
        return "medium"
    return "low"


def calibrate_tiers(sigmas: list[float] | np.ndarray) -> dict[str, float]:
    """Calibrate high / medium / low uncertainty thresholds from held-out sigma_log distribution."""
    arr = np.asarray(sigmas, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    if len(arr) < 4:
        return dict(DEFAULT_TIER_THRESHOLDS)
    q45, q80 = np.quantile(arr, [0.45, 0.80])
    # Ensure strict ordering even on degenerate distributions
    if q80 <= q45:
        q80 = q45 + 1e-3
    return {
        "high_max_sigma": round(float(q45), 5),
        "medium_max_sigma": round(float(q80), 5),
    }


def aggregate_predictions(
    records: list[dict[str, Any]],
    mu_arr: np.ndarray,
    b_arr: np.ndarray,
    h_arr: np.ndarray,
    tier_thresholds: dict[str, float] | None = None,
    top_photos: int = 5,
    include_photos: bool = True,
) -> dict[str, dict[str, Any]]:
    """Aggregate per-view predictions to per-building predictions using inverse-variance weighting."""
    by_bid: dict[str, list[int]] = defaultdict(list)
    for i, rec in enumerate(records):
        by_bid[rec["id"]].append(i)

    thresholds = tier_thresholds or DEFAULT_TIER_THRESHOLDS
    out: dict[str, dict[str, Any]] = {}

    for bid, idxs in by_bid.items():
        mus = mu_arr[idxs]
        bs = b_arr[idxs]
        hs = h_arr[idxs]

        ws = 1.0 / (bs ** 2 + 1e-4)
        w_sum = float(ws.sum())

        mu_bld = float(np.clip((ws * mus).sum() / w_sum, 0.0, 5.0))
        h_mu_bld = float(np.clip((ws * hs).sum() / w_sum, 0.0, 6.2))

        pred_levels = max(1.0, float(math.expm1(mu_bld)))
        pred_levels_int = max(1, int(round(pred_levels)))
        pred_height_m = max(1.0, float(math.expm1(h_mu_bld)))

        # Combined building uncertainty: inverse-variance precision + between-view disagreement
        var_between = float((ws * ((mus - mu_bld) ** 2)).sum() / w_sum) if len(idxs) >= 2 else 0.0
        sigma_log = math.sqrt((1.0 / w_sum) + var_between)

        view_levels = np.maximum(1.0, np.expm1(np.clip(mus, 0.0, 5.0)))
        n_views = len(idxs)
        view_spread = round(float(np.std(view_levels)), 3) if n_views >= 2 else None

        first_rec = records[idxs[0]]
        entry: dict[str, Any] = {
            "pred_levels": round(pred_levels, 3),
            "pred_levels_int": pred_levels_int,
            "pred_height_m": round(pred_height_m, 2),
            "sigma_log": round(sigma_log, 5),
            "view_spread": view_spread,
            "n_views": n_views,
            "conf_tier": assign_conf_tier(sigma_log, thresholds),
            "src": first_rec["src"],
            "kind": first_rec["kind"],
        }
        if first_rec["e"] is not None and first_rec["n"] is not None:
            entry["e"] = round(first_rec["e"], 1)
            entry["n"] = round(first_rec["n"], 1)

        if include_photos:
            # Rank views by lowest uncertainty (highest weight)
            order = np.argsort(-ws)[:top_photos]
            photos_list = []
            for k in order:
                r = records[idxs[int(k)]]
                lv_v = max(1.0, float(math.expm1(float(np.clip(mus[int(k)], 0.0, 5.0)))))
                ht_v = max(1.0, float(math.expm1(float(np.clip(hs[int(k)], 0.0, 6.2)))))
                photos_list.append(
                    {
                        "photo": r["photo"],
                        "crop": r["crop"],
                        "pred_levels": round(lv_v, 2),
                        "pred_height_m": round(ht_v, 1),
                        "sigma_log": round(float(bs[int(k)]), 4),
                        "dist": round(float(r["dist"]), 1),
                    }
                )
            entry["photos"] = photos_list

        out[bid] = entry

    return out


def _group_metrics(preds: np.ndarray, gts: np.ndarray) -> dict[str, Any]:
    n = len(gts)
    if n == 0:
        return {"n": 0}
    err = preds - gts
    abs_err = np.abs(err)
    rel_err = abs_err / np.maximum(gts, 1.0)
    signed_rel = err / np.maximum(gts, 1.0)
    pred_int = np.maximum(1.0, np.rint(preds))
    abs_err_int = np.abs(pred_int - gts)
    return {
        "n": int(n),
        "mae_floors": round(float(np.mean(abs_err)), 4),
        "rmse_floors": round(float(np.sqrt(np.mean(err ** 2))), 4),
        "median_ae_floors": round(float(np.median(abs_err)), 4),
        "within_1_pct": round(float(100.0 * np.mean(abs_err <= 1.0)), 2),
        "within_2_pct": round(float(100.0 * np.mean(abs_err <= 2.0)), 2),
        "within_1_int_pct": round(float(100.0 * np.mean(abs_err_int <= 1.0)), 2),
        "within_2_int_pct": round(float(100.0 * np.mean(abs_err_int <= 2.0)), 2),
        "median_rel_err_pct": round(float(100.0 * np.median(rel_err)), 2),
        "bias_floors": round(float(np.mean(err)), 4),
        "bias_pct": round(float(100.0 * np.mean(signed_rel)), 2),
    }


def compute_eval_metrics(
    bld_preds: dict[str, dict[str, Any]],
    gt_records: list[dict[str, Any]],
    tier_thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compute full building-level evaluation metrics, bucket/source breakdowns & uncertainty calibration."""
    # Deduplicate ground truth per building
    gt_by_bid: dict[str, dict[str, Any]] = {}
    views_by_bid: dict[str, int] = defaultdict(int)
    for rec in gt_records:
        if not is_valid_gt_record(rec):
            continue
        bid = rec["id"]
        views_by_bid[bid] += 1
        if bid not in gt_by_bid:
            gt_by_bid[bid] = {
                "gt_levels": float(rec["gt_levels"]),
                "gt_height": rec.get("gt_height"),
                "src": rec["src"],
            }

    matched_bids = [bid for bid in gt_by_bid if bid in bld_preds]
    if not matched_bids:
        return {"n_buildings": 0, "error": "No overlapping buildings between predictions and ground truth."}

    preds = np.array([float(bld_preds[b]["pred_levels"]) for b in matched_bids], dtype=np.float64)
    gts = np.array([gt_by_bid[b]["gt_levels"] for b in matched_bids], dtype=np.float64)
    sigmas = np.array([float(bld_preds[b]["sigma_log"]) for b in matched_bids], dtype=np.float64)
    srcs = [gt_by_bid[b]["src"] for b in matched_bids]
    buckets = np.array([level_to_bucket(lv) for lv in gts], dtype=np.int64)

    overall = _group_metrics(preds, gts)
    overall["n_views"] = int(sum(views_by_bid[b] for b in matched_bids))
    overall["mean_views_per_building"] = round(overall["n_views"] / len(matched_bids), 2)

    # Height head metrics where gt_height is available
    h_preds = []
    h_gts = []
    for b in matched_bids:
        gh = gt_by_bid[b]["gt_height"]
        ph = _safe_float(bld_preds[b].get("pred_height_m"))
        if gh is not None and ph is not None and MIN_GT_HEIGHT <= gh <= MAX_GT_HEIGHT:
            h_preds.append(ph)
            h_gts.append(gh)
    height_metrics: dict[str, Any] = {"n": len(h_gts)}
    if h_gts:
        hp = np.asarray(h_preds, dtype=np.float64)
        hg = np.asarray(h_gts, dtype=np.float64)
        h_err = hp - hg
        h_abs = np.abs(h_err)
        height_metrics.update(
            {
                "mae_m": round(float(np.mean(h_abs)), 3),
                "median_ae_m": round(float(np.median(h_abs)), 3),
                "median_rel_err_pct": round(float(100.0 * np.median(h_abs / hg)), 2),
                "bias_m": round(float(np.mean(h_err)), 3),
                "bias_pct": round(float(100.0 * np.mean(h_err / hg)), 2),
            }
        )

    # Breakdown by floor bucket
    by_bucket: dict[str, Any] = {}
    for k, name in enumerate(BUCKET_NAMES):
        mask = buckets == k
        if np.any(mask):
            by_bucket[name] = _group_metrics(preds[mask], gts[mask])
        else:
            by_bucket[name] = {"n": 0}

    # Breakdown by source (hdb vs osm_levels)
    by_source: dict[str, Any] = {}
    for src in GT_SOURCES:
        mask = np.array([s == src for s in srcs], dtype=bool)
        if np.any(mask):
            by_source[src] = _group_metrics(preds[mask], gts[mask])
        else:
            by_source[src] = {"n": 0}

    # Uncertainty calibration by quartiles of sigma_log
    order = np.argsort(sigmas)
    quartile_chunks = np.array_split(order, min(4, len(order)))
    quartiles: dict[str, Any] = {}
    q_labels = ("Q1_lowest_uncert", "Q2", "Q3", "Q4_highest_uncert")
    for qi, q_idx in enumerate(quartile_chunks):
        lbl = q_labels[qi] if qi < len(q_labels) else f"Q{qi + 1}"
        qm = _group_metrics(preds[q_idx], gts[q_idx])
        qm["sigma_min"] = round(float(sigmas[q_idx].min()), 5)
        qm["sigma_max"] = round(float(sigmas[q_idx].max()), 5)
        qm["sigma_mean"] = round(float(sigmas[q_idx].mean()), 5)
        quartiles[lbl] = qm

    log_abs_err = np.abs(np.log1p(preds) - np.log1p(gts))
    abs_err = np.abs(preds - gts)
    rho_log = None
    rho_floors = None
    if len(sigmas) >= 3 and np.std(sigmas) > 0:
        if np.std(log_abs_err) > 0:
            r = spearmanr(sigmas, log_abs_err).statistic
            rho_log = round(float(r), 4) if math.isfinite(r) else None
        if np.std(abs_err) > 0:
            r = spearmanr(sigmas, abs_err).statistic
            rho_floors = round(float(r), 4) if math.isfinite(r) else None

    thresholds = tier_thresholds or calibrate_tiers(sigmas)
    by_tier: dict[str, Any] = {}
    for tier_name in ("high", "medium", "low"):
        mask = np.array([assign_conf_tier(float(s), thresholds) == tier_name for s in sigmas], dtype=bool)
        if np.any(mask):
            tm = _group_metrics(preds[mask], gts[mask])
            tm["pct_of_buildings"] = round(100.0 * float(mask.mean()), 2)
            by_tier[tier_name] = tm
        else:
            by_tier[tier_name] = {"n": 0, "pct_of_buildings": 0.0}

    return {
        "n_buildings": len(matched_bids),
        "n_gt_total_in_split": len(gt_by_bid),
        "overall": overall,
        "height_head": height_metrics,
        "by_bucket": by_bucket,
        "by_source": by_source,
        "uncertainty_calibration": {
            "spearman_sigma_vs_log_err": rho_log,
            "spearman_sigma_vs_floor_err": rho_floors,
            "quartiles": quartiles,
            "tier_thresholds": thresholds,
            "by_tier": by_tier,
        },
    }


def format_metrics_report(metrics: dict[str, Any], title: str = "Evaluation") -> str:
    """Render a compact, readable CLI summary of building-level evaluation metrics."""
    if metrics.get("n_buildings", 0) == 0:
        return f"=== {title}: no matched buildings ==="

    ov = metrics["overall"]
    lines = [
        f"=== {title} (n={metrics['n_buildings']} buildings, {ov['n_views']} views) ===",
        (
            f"Overall: MAE={ov['mae_floors']:.3f} fl | MedAE={ov['median_ae_floors']:.3f} fl | "
            f"RMSE={ov['rmse_floors']:.3f} | +-1fl={ov['within_1_pct']:.1f}% | "
            f"+-2fl={ov['within_2_pct']:.1f}% | MedRel={ov['median_rel_err_pct']:.1f}% | "
            f"Bias={ov['bias_pct']:+.2f}%"
        ),
    ]

    hh = metrics.get("height_head", {})
    if hh.get("n", 0) > 0:
        lines.append(
            f"Height head (n={hh['n']}): MAE={hh['mae_m']:.2f} m | MedAE={hh['median_ae_m']:.2f} m | "
            f"MedRel={hh['median_rel_err_pct']:.1f}% | Bias={hh['bias_pct']:+.2f}%"
        )

    lines.append("By source:")
    for src, m in metrics["by_source"].items():
        if m.get("n", 0) > 0:
            lines.append(
                f"  {src:<10s} n={m['n']:<5d} MAE={m['mae_floors']:.3f}  MedAE={m['median_ae_floors']:.3f}  "
                f"+-1fl={m['within_1_pct']:5.1f}%  +-2fl={m['within_2_pct']:5.1f}%  "
                f"MedRel={m['median_rel_err_pct']:5.1f}%  Bias={m['bias_pct']:+6.2f}%"
            )

    lines.append("By floor bucket:")
    for bname in BUCKET_NAMES:
        m = metrics["by_bucket"].get(bname, {"n": 0})
        if m.get("n", 0) > 0:
            lines.append(
                f"  {bname:<6s}     n={m['n']:<5d} MAE={m['mae_floors']:.3f}  MedAE={m['median_ae_floors']:.3f}  "
                f"+-1fl={m['within_1_pct']:5.1f}%  +-2fl={m['within_2_pct']:5.1f}%  "
                f"MedRel={m['median_rel_err_pct']:5.1f}%  Bias={m['bias_pct']:+6.2f}%"
            )

    uc = metrics["uncertainty_calibration"]
    lines.append(
        f"Uncertainty calibration (Spearman sigma vs |log_err|={uc['spearman_sigma_vs_log_err']}, "
        f"vs |fl_err|={uc['spearman_sigma_vs_floor_err']}):"
    )
    for qlbl, qm in uc["quartiles"].items():
        lines.append(
            f"  {qlbl:<18s} n={qm['n']:<5d} sigma=[{qm['sigma_min']:.3f},{qm['sigma_max']:.3f}]  "
            f"MAE={qm['mae_floors']:.3f}  MedAE={qm['median_ae_floors']:.3f}  "
            f"+-1fl={qm['within_1_pct']:5.1f}%  +-2fl={qm['within_2_pct']:5.1f}%"
        )

    lines.append("Calibrated confidence tiers:")
    for tname in ("high", "medium", "low"):
        tm = uc["by_tier"].get(tname, {"n": 0})
        if tm.get("n", 0) > 0:
            lines.append(
                f"  {tname:<8s} n={tm['n']:<5d} ({tm['pct_of_buildings']:4.1f}%)  "
                f"MAE={tm['mae_floors']:.3f}  MedAE={tm['median_ae_floors']:.3f}  "
                f"+-1fl={tm['within_1_pct']:5.1f}%  +-2fl={tm['within_2_pct']:5.1f}%"
            )

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Subcommand: train
# ---------------------------------------------------------------------------

def train_one_epoch(
    model: LevelCounterNet,
    loader: DataLoader,
    optimizer: torch.optim.Optimizer,
    scaler: torch.amp.GradScaler,
    device: torch.device,
    epoch: int,
    total_epochs: int,
    w_height: float,
    w_bucket: float,
) -> dict[str, float]:
    model.train()
    use_amp = device.type == "cuda"
    pin_mem = device.type == "cuda"

    sums = defaultdict(float)
    n_steps = 0

    pbar = tqdm(loader, desc=f"Epoch {epoch:02d}/{total_epochs:02d} [train]", leave=False, dynamic_ncols=True)
    for batch in pbar:
        x = batch["x"].to(device, non_blocking=pin_mem)
        geo = batch["geo"].to(device, non_blocking=pin_mem)
        batch_dev = {
            "y_log_levels": batch["y_log_levels"].to(device, non_blocking=pin_mem),
            "y_log_height": batch["y_log_height"].to(device, non_blocking=pin_mem),
            "has_height": batch["has_height"].to(device, non_blocking=pin_mem),
            "bucket": batch["bucket"].to(device, non_blocking=pin_mem),
            "weight": batch["weight"].to(device, non_blocking=pin_mem),
        }

        optimizer.zero_grad(set_to_none=True)
        amp_ctx = torch.amp.autocast("cuda", enabled=True) if use_amp else contextlib.nullcontext()
        with amp_ctx:
            out = model(x, geo)
        # Loss in float32: the uncertainty terms lose precision in half precision
        out = {k: v.float() for k, v in out.items()}
        loss, parts = multitask_loss(out, batch_dev, w_height=w_height, w_bucket=w_bucket)

        if use_amp:
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=2.0)
            scaler.step(optimizer)
            scaler.update()
        else:
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=2.0)
            optimizer.step()

        for k, v in parts.items():
            sums[k] += v
        n_steps += 1
        pbar.set_postfix(loss=f"{sums['total'] / n_steps:.3f}", nll=f"{sums['laplace'] / n_steps:.3f}")

    return {k: v / max(n_steps, 1) for k, v in sums.items()}


def cmd_train(args: argparse.Namespace) -> None:
    set_seed(args.seed)
    device = resolve_device(args.device)
    manifest_path = pathlib.Path(args.manifest) if args.manifest else default_manifest_path(args.region)
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    eval_out = (
        pathlib.Path(args.eval_out)
        if args.eval_out
        else ROOT / "data" / "heights" / args.region / f"cv_eval_{args.arch}.json"
    )
    eval_out.parent.mkdir(parents=True, exist_ok=True)

    print(f"[train] Region={args.region} | Arch={args.arch} | Device={device}")
    if device.type == "cuda":
        props = torch.cuda.get_device_properties(device)
        print(f"[train] GPU: {props.name} ({props.total_memory / (1024 ** 3):.1f} GB VRAM)")

    all_records = load_manifest(manifest_path, verify_files=True)
    bid_to_split, split_meta = assign_spatial_splits(
        all_records,
        block_size=args.block_size,
        seed=args.seed,
        frozen=(
            torch.load(args.split_from, map_location="cpu", weights_only=True)["split_meta"]
            if args.split_from
            else None
        ),
    )

    train_recs: list[dict[str, Any]] = []
    val_recs: list[dict[str, Any]] = []
    test_recs: list[dict[str, Any]] = []
    for rec in all_records:
        if not is_valid_gt_record(rec):
            continue
        sp = bid_to_split.get(rec["id"])
        if sp == "train":
            train_recs.append(rec)
        elif sp == "val":
            val_recs.append(rec)
        elif sp == "test":
            test_recs.append(rec)

    if args.max_views_per_building > 0:
        rng = random.Random(args.seed)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in train_recs:
            grouped[r["id"]].append(r)
        capped: list[dict[str, Any]] = []
        for bid in sorted(grouped):
            rows = grouped[bid]
            if len(rows) > args.max_views_per_building:
                rng.shuffle(rows)
                rows = rows[: args.max_views_per_building]
            capped.extend(rows)
        train_recs = capped

    print(
        f"[train] Spatial blocks (2km): train={split_meta['n_blocks']['train']} "
        f"val={split_meta['n_blocks']['val']} test={split_meta['n_blocks']['test']}"
    )
    print(
        f"[train] Buildings: train={split_meta['n_buildings']['train']} ({len(train_recs)} crops) | "
        f"val={split_meta['n_buildings']['val']} ({len(val_recs)} crops) | "
        f"test={split_meta['n_buildings']['test']} ({len(test_recs)} crops)"
    )

    if not train_recs:
        raise RuntimeError("Training set is empty after filtering.")

    bucket_weights = compute_bucket_weights(train_recs, max_weight=4.0)
    bw_str = " ".join(f"{name}:{w:.2f}" for name, w in zip(BUCKET_NAMES, bucket_weights))
    print(f"[train] Bucket sample weights (capped 4.0): {bw_str}")

    train_ds = FacadeCropDataset(train_recs, train=True, bucket_weights=bucket_weights)
    pin_mem = device.type == "cuda"
    train_loader = DataLoader(
        train_ds,
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.workers,
        pin_memory=pin_mem,
        drop_last=(len(train_ds) >= args.batch_size),
        persistent_workers=(args.workers > 0),
    )

    model = LevelCounterNet(
        arch=args.arch,
        pretrained=not args.no_pretrained,
        dropout=args.dropout,
    ).to(device)

    # Lower LR on pretrained backbone vs randomly initialized geometric & multi-task heads
    backbone_params = list(model.backbone.parameters())
    backbone_ids = {id(p) for p in backbone_params}
    head_params = [p for p in model.parameters() if id(p) not in backbone_ids]
    optimizer = torch.optim.AdamW(
        [
            {"params": backbone_params, "lr": args.lr * 0.33},
            {"params": head_params, "lr": args.lr},
        ],
        weight_decay=args.weight_decay,
    )

    warmup_epochs = 1 if args.epochs >= 4 else 0
    if warmup_epochs > 0:
        warmup = torch.optim.lr_scheduler.LinearLR(
            optimizer, start_factor=0.2, end_factor=1.0, total_iters=warmup_epochs
        )
        cosine = torch.optim.lr_scheduler.CosineAnnealingLR(
            optimizer, T_max=max(1, args.epochs - warmup_epochs), eta_min=1e-6
        )
        scheduler: torch.optim.lr_scheduler.LRScheduler = torch.optim.lr_scheduler.SequentialLR(
            optimizer, schedulers=[warmup, cosine], milestones=[warmup_epochs]
        )
    else:
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
            optimizer, T_max=max(1, args.epochs), eta_min=1e-6
        )

    scaler = torch.amp.GradScaler("cuda", enabled=(device.type == "cuda"))

    best_val_mae = float("inf")
    best_epoch = 0
    epochs_no_improve = 0
    history: list[dict[str, Any]] = []
    t0 = time.time()

    eval_recs = val_recs if val_recs else train_recs[: min(len(train_recs), 500)]
    eval_label = "val" if val_recs else "train_sub"
    # Starting workers takes many seconds on Windows, so keep the validation ones alive across epochs
    val_workers = min(args.workers, 2)
    val_loader = DataLoader(
        FacadeCropDataset(eval_recs),
        batch_size=max(args.batch_size, 32),
        num_workers=val_workers,
        pin_memory=pin_mem,
        persistent_workers=(val_workers > 0),
    )

    for epoch in range(1, args.epochs + 1):
        ep_t0 = time.time()
        tr_loss = train_one_epoch(
            model=model,
            loader=train_loader,
            optimizer=optimizer,
            scaler=scaler,
            device=device,
            epoch=epoch,
            total_epochs=args.epochs,
            w_height=args.w_height,
            w_bucket=args.w_bucket,
        )
        scheduler.step()

        # Building-level validation
        v_mu, v_b, v_h = predict_crops_single_model(
            model,
            eval_recs,
            device=device,
            loader=val_loader,
            desc=f"Epoch {epoch:02d}/{args.epochs:02d} [{eval_label}]",
        )
        val_bld = aggregate_predictions(eval_recs, v_mu, v_b, v_h, include_photos=False)
        val_metrics = compute_eval_metrics(val_bld, eval_recs)
        val_mae = float(val_metrics["overall"]["mae_floors"])
        val_w1 = float(val_metrics["overall"]["within_1_pct"])
        val_w2 = float(val_metrics["overall"]["within_2_pct"])
        val_med = float(val_metrics["overall"]["median_ae_floors"])
        val_rho = val_metrics["uncertainty_calibration"]["spearman_sigma_vs_log_err"]

        dt = time.time() - ep_t0
        cur_lr = optimizer.param_groups[1]["lr"]
        improved = val_mae < best_val_mae
        mark = "*" if improved else ""
        print(
            f"Ep {epoch:02d}/{args.epochs:02d} ({dt:4.1f}s) lr={cur_lr:.2e} | "
            f"loss={tr_loss['total']:.3f} (nll={tr_loss['laplace']:.3f} h={tr_loss['height']:.3f} b={tr_loss['bucket']:.3f}) | "
            f"{eval_label} MAE={val_mae:.3f} MedAE={val_med:.3f} +-1={val_w1:.1f}% +-2={val_w2:.1f}% rho={val_rho} {mark}"
        )

        history.append(
            {
                "epoch": epoch,
                "train_loss": {k: round(v, 5) for k, v in tr_loss.items()},
                "val_mae_floors": val_mae,
                "val_median_ae_floors": val_med,
                "val_within_1_pct": val_w1,
                "val_within_2_pct": val_w2,
                "val_spearman": val_rho,
            }
        )

        if improved:
            best_val_mae = val_mae
            best_epoch = epoch
            epochs_no_improve = 0
            val_sigmas = [v["sigma_log"] for v in val_bld.values()]
            ckpt = {
                "arch": args.arch,
                "model_state_dict": {k: v.cpu() for k, v in model.state_dict().items()},
                "config": {
                    "img_w": IMG_W,
                    "img_h": IMG_H,
                    "dropout": args.dropout,
                    "geo_dim": 3,
                    "num_buckets": NUM_BUCKETS,
                    "in_channels": 5,
                },
                "bucket_weights": bucket_weights,
                "split_meta": split_meta,
                "best_epoch": best_epoch,
                "best_val_mae": best_val_mae,
                "calibration": {
                    "tier_thresholds": calibrate_tiers(val_sigmas),
                    "source": eval_label,
                },
                "train_args": {k: v for k, v in vars(args).items() if k != "func"},
            }
            torch.save(ckpt, out_path)
        else:
            epochs_no_improve += 1
            if args.patience > 0 and epochs_no_improve >= args.patience:
                print(f"[train] Early stopping at epoch {epoch} (no improvement for {args.patience} epochs).")
                break

    total_time = time.time() - t0
    print(f"[train] Finished in {total_time / 60.0:.1f} min. Best epoch={best_epoch}, val MAE={best_val_mae:.3f} fl.")

    if best_epoch == 0:
        raise RuntimeError("Validation MAE was never finite, so no checkpoint was saved.")

    # Reload best checkpoint and evaluate on held-out spatial test set
    best_ckpt = torch.load(out_path, map_location=device, weights_only=True)
    model.load_state_dict(best_ckpt["model_state_dict"])

    test_metrics: dict[str, Any] = {}
    if test_recs:
        t_mu, t_b, t_h = predict_crops_single_model(
            model,
            test_recs,
            device=device,
            batch_size=max(args.batch_size, 32),
            workers=args.workers,
            tta=False,
            desc="Held-out spatial test",
        )
        test_bld = aggregate_predictions(test_recs, t_mu, t_b, t_h, include_photos=False)
        test_sigmas = [v["sigma_log"] for v in test_bld.values()]
        test_thresholds = calibrate_tiers(test_sigmas)
        test_metrics = compute_eval_metrics(test_bld, test_recs, tier_thresholds=test_thresholds)

        # Store test-calibrated uncertainty thresholds & test metrics inside the saved checkpoint
        best_ckpt["calibration"] = {
            "tier_thresholds": test_thresholds,
            "source": "held_out_spatial_test",
        }
        best_ckpt["test_metrics"] = test_metrics
        torch.save(best_ckpt, out_path)

        print()
        print(format_metrics_report(test_metrics, title=f"Held-out Spatial Test ({args.arch})"))
    else:
        print("[train] Warning: no held-out test records available to evaluate.")

    eval_summary = {
        "region": args.region,
        "arch": args.arch,
        "checkpoint": str(out_path),
        "best_epoch": best_epoch,
        "best_val_mae_floors": best_val_mae,
        "train_minutes": round(total_time / 60.0, 2),
        "split_meta": {
            "seed": split_meta["seed"],
            "block_size": split_meta["block_size"],
            "n_blocks": split_meta["n_blocks"],
            "n_buildings": split_meta["n_buildings"],
        },
        "test_metrics": test_metrics,
        "history": history,
    }
    eval_out.write_text(json.dumps(eval_summary, indent=2), encoding="utf-8")
    print(f"\n[train] Saved checkpoint -> {out_path}")
    print(f"[train] Saved eval summary -> {eval_out}")


# ---------------------------------------------------------------------------
# Subcommand: infer
# ---------------------------------------------------------------------------

def _load_checkpoint_model(ckpt_path: pathlib.Path, device: torch.device) -> tuple[LevelCounterNet, dict[str, Any]]:
    if not ckpt_path.exists():
        raise FileNotFoundError(f"Checkpoint not found: {ckpt_path}")
    ckpt = torch.load(ckpt_path, map_location=device, weights_only=True)
    cfg = ckpt.get("config", {})
    model = LevelCounterNet(
        arch=ckpt["arch"],
        pretrained=False,
        dropout=float(cfg.get("dropout", 0.2)),
        geo_dim=int(cfg.get("geo_dim", 3)),
        num_buckets=int(cfg.get("num_buckets", NUM_BUCKETS)),
        in_channels=int(cfg.get("in_channels", 5)),
    ).to(device)
    model.load_state_dict(ckpt["model_state_dict"])
    model.eval()
    return model, ckpt


def cmd_infer(args: argparse.Namespace) -> None:
    device = resolve_device(args.device)
    manifest_path = pathlib.Path(args.manifest) if args.manifest else default_manifest_path(args.region)
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    records = load_manifest(manifest_path, verify_files=True)
    if not records:
        raise RuntimeError(f"No valid crops found in {manifest_path}")

    model_paths = [pathlib.Path(p) for p in args.models]
    print(
        f"[infer] Region={args.region} | Crops={len(records)} | "
        f"Models={len(model_paths)} | Device={device} | TTA={args.tta}"
    )

    per_model_outputs: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    high_ths: list[float] = []
    med_ths: list[float] = []
    arches: list[str] = []
    split_metas: list[dict[str, Any]] = []

    t0 = time.time()
    for i, mp in enumerate(model_paths, start=1):
        model, ckpt = _load_checkpoint_model(mp, device)
        arch = ckpt.get("arch", "unknown")
        arches.append(arch)
        split_metas.append(ckpt["split_meta"])
        cal = ckpt.get("calibration", {}).get("tier_thresholds")
        if cal and "high_max_sigma" in cal and "medium_max_sigma" in cal:
            high_ths.append(float(cal["high_max_sigma"]))
            med_ths.append(float(cal["medium_max_sigma"]))

        mu, b, h_mu = predict_crops_single_model(
            model=model,
            records=records,
            device=device,
            batch_size=args.batch_size,
            workers=args.workers,
            tta=args.tta,
            desc=f"Infer [{i}/{len(model_paths)} {arch}]",
        )
        per_model_outputs.append((mu, b, h_mu))
        del model
        if device.type == "cuda":
            torch.cuda.empty_cache()

    mu_ens, b_ens, h_ens = ensemble_view_predictions(per_model_outputs)

    if high_ths and med_ths:
        tier_thresholds = {
            "high_max_sigma": round(float(np.mean(high_ths)), 5),
            "medium_max_sigma": round(float(np.mean(med_ths)), 5),
        }
    else:
        tier_thresholds = dict(DEFAULT_TIER_THRESHOLDS)

    buildings = aggregate_predictions(
        records=records,
        mu_arr=mu_ens,
        b_arr=b_ens,
        h_arr=h_ens,
        tier_thresholds=tier_thresholds,
        top_photos=args.top_photos,
        include_photos=True,
    )

    # Ensembling, TTA and extra views change sigma, so calibrate on these predictions' own held-out test buildings
    split = common_split(split_metas)
    bid_to_split, _ = assign_spatial_splits(records, frozen=split)
    test_sigmas = [buildings[bid]["sigma_log"] for bid, sp in bid_to_split.items() if sp == "test"]
    n_test_blocks = len(split["test_blocks"])
    if n_test_blocks < max(len(m["test_blocks"]) for m in split_metas):
        print(
            f"[infer] WARNING: the models share only {n_test_blocks} test blocks. "
            "Train ensemble members with --split-from to keep the full test set."
        )
    if len(test_sigmas) >= 20:
        tier_thresholds = calibrate_tiers(test_sigmas)
        for bld in buildings.values():
            bld["conf_tier"] = assign_conf_tier(bld["sigma_log"], tier_thresholds)
    else:
        print(f"[infer] WARNING: only {len(test_sigmas)} test buildings; using the checkpoints' own tier thresholds.")

    tier_counts = {"high": 0, "medium": 0, "low": 0}
    src_counts: dict[str, int] = defaultdict(int)
    pred_lvs = []
    for b in buildings.values():
        tier_counts[b["conf_tier"]] += 1
        src_counts[b["src"]] += 1
        pred_lvs.append(b["pred_levels"])

    elapsed = time.time() - t0
    payload = {
        "meta": {
            "region": args.region,
            "manifest": str(manifest_path),
            "models": [str(p) for p in model_paths],
            "arches": arches,
            "tta": bool(args.tta),
            "n_crops": len(records),
            "n_buildings": len(buildings),
            "split_meta": split,
            "tier_thresholds": tier_thresholds,
            "tier_counts": tier_counts,
            "source_counts": dict(sorted(src_counts.items())),
            "elapsed_sec": round(elapsed, 2),
        },
        "buildings": buildings,
    }
    # Compact JSON (no indentation) to keep full-Singapore prediction files small and fast to parse
    out_path.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")

    arr_lv = np.asarray(pred_lvs, dtype=np.float64)
    print(f"\n[infer] Done in {elapsed:.1f}s ({len(records) / max(elapsed, 1e-3):.1f} crops/s)")
    print(f"[infer] Buildings predicted: {len(buildings)} (from {len(records)} crops)")
    print(
        f"[infer] Predicted levels: median={np.median(arr_lv):.2f}, mean={np.mean(arr_lv):.2f}, "
        f"p90={np.quantile(arr_lv, 0.9):.1f}, max={np.max(arr_lv):.1f}"
    )
    print(
        f"[infer] Confidence tiers (high<={tier_thresholds['high_max_sigma']:.3f}, "
        f"med<={tier_thresholds['medium_max_sigma']:.3f}): "
        f"high={tier_counts['high']} ({100 * tier_counts['high'] / len(buildings):.1f}%), "
        f"medium={tier_counts['medium']} ({100 * tier_counts['medium'] / len(buildings):.1f}%), "
        f"low={tier_counts['low']} ({100 * tier_counts['low'] / len(buildings):.1f}%)"
    )
    print(f"[infer] By source: {dict(sorted(src_counts.items()))}")
    print(f"[infer] Saved predictions -> {out_path}")


# ---------------------------------------------------------------------------
# Subcommand: eval
# ---------------------------------------------------------------------------

def cmd_eval(args: argparse.Namespace) -> None:
    manifest_path = pathlib.Path(args.manifest) if args.manifest else default_manifest_path(args.region)
    preds_path = pathlib.Path(args.preds)
    if not preds_path.exists():
        raise FileNotFoundError(f"Predictions file not found: {preds_path}")

    raw_preds = json.loads(preds_path.read_text(encoding="utf-8"))
    if isinstance(raw_preds, dict) and "buildings" in raw_preds:
        bld_preds = raw_preds["buildings"]
        tier_thresholds = raw_preds.get("meta", {}).get("tier_thresholds")
        frozen = raw_preds.get("meta", {}).get("split_meta")
    else:
        bld_preds = raw_preds
        tier_thresholds = None
        frozen = None
    if frozen is None and args.split != "all":
        raise ValueError(f"{preds_path} does not record its training split; re-run infer, or use --split all.")

    # No need to verify image files on disk during pure prediction evaluation
    all_records = load_manifest(manifest_path, verify_files=False)
    bid_to_split, split_meta = assign_spatial_splits(
        all_records,
        frozen=frozen,
    )

    if args.split == "all":
        eval_recs = [r for r in all_records if is_valid_gt_record(r)]
        split_title = f"All GT Buildings ({args.region})"
    else:
        eval_recs = [
            r for r in all_records if is_valid_gt_record(r) and bid_to_split.get(r["id"]) == args.split
        ]
        split_title = f"Held-out Spatial {args.split.upper()} ({args.region})"

    metrics = compute_eval_metrics(bld_preds, eval_recs, tier_thresholds=tier_thresholds)
    print(format_metrics_report(metrics, title=split_title))

    if args.out:
        out_path = pathlib.Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "region": args.region,
            "preds": str(preds_path),
            "split": args.split,
            "split_meta": {
                "seed": split_meta["seed"],
                "block_size": split_meta["block_size"],
                "n_blocks": split_meta["n_blocks"],
                "n_buildings": split_meta["n_buildings"],
            },
            "metrics": metrics,
        }
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\n[eval] Saved report -> {out_path}")


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="GPU-trained CV model for counting building levels from KartaView street-level crops."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # train
    p_tr = sub.add_parser("train", help="Train LevelCounterNet with strict spatial-block CV split.")
    p_tr.add_argument("--region", default="singapore", help="Region name (default: singapore)")
    p_tr.add_argument("--manifest", default=None, help="Override path to manifest.jsonl")
    p_tr.add_argument(
        "--arch",
        default="convnext_tiny",
        choices=("convnext_tiny", "resnet34"),
        help="Backbone architecture (default: convnext_tiny)",
    )
    p_tr.add_argument("--epochs", type=int, default=20, help="Max training epochs (default: 20)")
    p_tr.add_argument("--batch-size", type=int, default=24, help="Batch size (default: 24, safe for 8 GB VRAM)")
    p_tr.add_argument("--lr", type=float, default=3e-4, help="Head learning rate; backbone uses 0.33x (default: 3e-4)")
    p_tr.add_argument("--weight-decay", type=float, default=1e-2, help="AdamW weight decay (default: 1e-2)")
    p_tr.add_argument("--dropout", type=float, default=0.2, help="Head dropout (default: 0.2)")
    p_tr.add_argument("--w-height", type=float, default=0.5, help="Auxiliary height head loss weight (default: 0.5)")
    p_tr.add_argument("--w-bucket", type=float, default=0.25, help="Auxiliary bucket head loss weight (default: 0.25)")
    p_tr.add_argument("--patience", type=int, default=6, help="Early stopping patience; 0 disables (default: 6)")
    p_tr.add_argument("--workers", type=int, default=4, help="DataLoader workers (default: 4)")
    p_tr.add_argument("--seed", type=int, default=42, help="Random seed (default: 42)")
    p_tr.add_argument("--block-size", type=float, default=2000.0, help="Spatial block size in metres (default: 2000)")
    p_tr.add_argument(
        "--split-from",
        default=None,
        help="Reuse the spatial split saved in this checkpoint (use it for every further ensemble member)",
    )
    p_tr.add_argument(
        "--max-views-per-building",
        type=int,
        default=0,
        help="Optional cap on training crops per building (default: 0 = unlimited)",
    )
    p_tr.add_argument("--no-pretrained", action="store_true", help="Disable ImageNet pretrained weights")
    p_tr.add_argument("--device", default="auto", help="Device: auto | cuda | cpu (default: auto)")
    p_tr.add_argument("--out", required=True, help="Output checkpoint path (.pt)")
    p_tr.add_argument("--eval-out", default=None, help="Override path for cv_eval_<arch>.json")
    p_tr.set_defaults(func=cmd_train)

    # infer
    p_in = sub.add_parser("infer", help="Run batched GPU inference (1+ checkpoints ensembled) over all crops.")
    p_in.add_argument("--region", default="singapore", help="Region name (default: singapore)")
    p_in.add_argument("--manifest", default=None, help="Override path to manifest.jsonl")
    p_in.add_argument("--models", nargs="+", required=True, help="One or more trained .pt checkpoints to ensemble")
    p_in.add_argument("--out", required=True, help="Output predictions JSON path")
    p_in.add_argument("--batch-size", type=int, default=48, help="Inference batch size (default: 48)")
    p_in.add_argument("--workers", type=int, default=4, help="DataLoader workers (default: 4)")
    p_in.add_argument("--top-photos", type=int, default=5, help="Top view summaries per building (default: 5)")
    p_in.add_argument("--tta", action="store_true", help="Enable horizontal-flip test-time augmentation")
    p_in.add_argument("--device", default="auto", help="Device: auto | cuda | cpu (default: auto)")
    p_in.set_defaults(func=cmd_infer)

    # eval
    p_ev = sub.add_parser("eval", help="Evaluate saved building predictions on held-out spatial test split.")
    p_ev.add_argument("--region", default="singapore", help="Region name (default: singapore)")
    p_ev.add_argument("--manifest", default=None, help="Override path to manifest.jsonl")
    p_ev.add_argument("--preds", required=True, help="Path to cv_predictions.json")
    p_ev.add_argument(
        "--split",
        default="test",
        choices=("test", "val", "all"),
        help="Split to evaluate (default: test)",
    )
    p_ev.add_argument("--out", default=None, help="Optional output path to save eval report JSON")
    p_ev.set_defaults(func=cmd_eval)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
