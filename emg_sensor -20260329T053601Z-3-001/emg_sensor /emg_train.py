"""
EMG Authentication — Feature Extraction + Model Training
=========================================================
Run:
    python emg_train.py --csv emg_data.csv

Outputs:
    emg_features.csv     — extracted feature matrix (inspect this)
    emg_model.pkl        — trained model + scaler (used by auth script later)
    emg_report.txt       — classification report + confusion matrix

Requirements:
    pip install pandas numpy scikit-learn scipy joblib matplotlib
"""

import argparse
import os
import warnings
warnings.filterwarnings("ignore")

import pandas as pd
import numpy as np
from scipy.signal import butter, sosfilt, iirnotch, sosfilt
import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from sklearn.preprocessing import StandardScaler, LabelEncoder
from sklearn.svm import SVC
from sklearn.neighbors import KNeighborsClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.metrics import (classification_report, confusion_matrix,
                              ConfusionMatrixDisplay)
from sklearn.pipeline import Pipeline


# ── Config ────────────────────────────────────────────────────────────────────
SAMPLE_RATE     = 1000      # Hz — must match your Pico sampling rate
WINDOW_MS       = 250       # ms per feature window
OVERLAP_MS      = 125       # ms overlap between windows (50%)
ADC_MAX         = 65535     # Pico ADC is 16-bit
NOTCH_FREQ      = 50.0      # Hz — power line frequency (50 Hz India, 60 Hz US)
BANDPASS_LOW    = 20.0      # Hz
BANDPASS_HIGH   = 450.0     # Hz
MIN_REPS_WARN   = 5         # warn if a user has fewer than this many windows
# ─────────────────────────────────────────────────────────────────────────────

WINDOW_SAMPLES  = int(SAMPLE_RATE * WINDOW_MS  / 1000)   # 250 samples
STEP_SAMPLES    = int(SAMPLE_RATE * (WINDOW_MS - OVERLAP_MS) / 1000)  # 125 samples


# ══════════════════════════════════════════════════════════════════════════════
# STEP 1 — Load & validate CSV
# ══════════════════════════════════════════════════════════════════════════════

def load_data(csv_path):
    print(f"\n{'='*60}")
    print("STEP 1 — Loading data")
    print(f"{'='*60}")

    df = pd.read_csv(csv_path)
    print(f"  Rows loaded       : {len(df):,}")
    print(f"  Columns           : {list(df.columns)}")

    required = {"timestamp_ms", "raw_adc", "user_id", "gesture",
                "phase", "window_id"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"CSV missing columns: {missing}")

    # Only keep clench phase (all your data should be clench anyway)
    df = df[df["phase"] == "clench"].copy()
    print(f"  Clench rows       : {len(df):,}")

    # Normalise ADC to [-1, 1] range (standard for EMG processing)
    df["signal"] = (df["raw_adc"].astype(float) / ADC_MAX) * 2 - 1

    users = df["user_id"].unique()
    print(f"  Users found       : {list(users)}")

    if len(users) < 2:
        print("\n  ⚠  WARNING: Only one user in dataset.")
        print("     Model will train but evaluation will be meaningless.")
        print("     Collect data from at least one more user.\n")

    for user in users:
        udf    = df[df["user_id"] == user]
        n_reps = udf["window_id"].nunique()
        n_samp = len(udf)
        print(f"    {user:<20} {n_reps:>3} reps   {n_samp:>6} samples")
        if n_reps < MIN_REPS_WARN:
            print(f"    ⚠  {user} has fewer than {MIN_REPS_WARN} reps — consider collecting more")

    return df


# ══════════════════════════════════════════════════════════════════════════════
# STEP 2 — Signal filtering
# ══════════════════════════════════════════════════════════════════════════════

def build_filters(fs):
    """Build bandpass + notch filter objects once, reuse per signal."""
    # Bandpass 20–450 Hz (4th order Butterworth)
    bp_sos = butter(4, [BANDPASS_LOW, BANDPASS_HIGH],
                    btype="bandpass", fs=fs, output="sos")
    # Notch at 50 Hz (Q=30 — narrow notch)
    notch_b, notch_a = iirnotch(NOTCH_FREQ, Q=30, fs=fs)
    # Convert notch to SOS for numerical stability
    from scipy.signal import tf2sos
    notch_sos = tf2sos(notch_b, notch_a)
    return bp_sos, notch_sos


def filter_signal(signal_array, bp_sos, notch_sos):
    """Apply bandpass then notch filter to a 1-D numpy array."""
    s = sosfilt(bp_sos, signal_array)
    s = sosfilt(notch_sos, s)
    return s


# ══════════════════════════════════════════════════════════════════════════════
# STEP 3 — Feature extraction
# ══════════════════════════════════════════════════════════════════════════════

def extract_features_from_window(w):
    """
    Extract 7 time-domain features from a single window (numpy array).
    Returns a dict.
    """
    abs_w  = np.abs(w)
    rms    = np.sqrt(np.mean(w ** 2))
    mav    = np.mean(abs_w)
    var    = np.var(w)
    peak   = np.max(abs_w)
    # Zero crossing rate — number of sign changes per sample
    zcr    = np.sum(np.diff(np.sign(w)) != 0) / len(w)
    # Waveform length — cumulative sum of absolute differences
    wl     = np.sum(np.abs(np.diff(w)))
    # Mean absolute deviation
    mad    = np.mean(np.abs(w - np.mean(w)))

    return {
        "rms":  rms,
        "mav":  mav,
        "var":  var,
        "peak": peak,
        "zcr":  zcr,
        "wl":   wl,
        "mad":  mad,
    }


def extract_all_features(df):
    print(f"\n{'='*60}")
    print("STEP 2 — Filtering + feature extraction")
    print(f"{'='*60}")

    bp_sos, notch_sos = build_filters(SAMPLE_RATE)
    rows = []

    for user_id, user_df in df.groupby("user_id"):
        for win_id, rep_df in user_df.groupby("window_id"):
            signal_raw = rep_df.sort_values("sample_index")["signal"].values

            if len(signal_raw) < WINDOW_SAMPLES:
                # Rep too short — skip
                continue

            # Filter the entire rep signal first
            signal_filt = filter_signal(signal_raw, bp_sos, notch_sos)

            # Slide windows across the filtered rep
            start = 0
            while start + WINDOW_SAMPLES <= len(signal_filt):
                window = signal_filt[start : start + WINDOW_SAMPLES]
                feats  = extract_features_from_window(window)
                feats["user_id"]   = user_id
                feats["window_id"] = win_id
                feats["rep_start"] = start
                rows.append(feats)
                start += STEP_SAMPLES

    feat_df = pd.DataFrame(rows)
    print(f"  Feature windows extracted : {len(feat_df):,}")
    print(f"  Features per window       : rms, mav, var, peak, zcr, wl, mad")
    print(f"\n  Per-user window counts:")
    for user, cnt in feat_df["user_id"].value_counts().items():
        print(f"    {user:<20} {cnt:>4} windows")

    return feat_df


# ══════════════════════════════════════════════════════════════════════════════
# STEP 4 — Train models + evaluate
# ══════════════════════════════════════════════════════════════════════════════

FEATURE_COLS = ["rms", "mav", "var", "peak", "zcr", "wl", "mad"]

MODELS = {
    "SVM (RBF)":      SVC(kernel="rbf", C=10, gamma="scale",
                           probability=True, random_state=42),
    "KNN (k=5)":      KNeighborsClassifier(n_neighbors=5,
                                            metric="euclidean"),
    "Random Forest":  RandomForestClassifier(n_estimators=200,
                                              max_depth=None,
                                              random_state=42),
}


def train_and_evaluate(feat_df, output_dir):
    print(f"\n{'='*60}")
    print("STEP 3 — Model training + cross-validation")
    print(f"{'='*60}")

    X = feat_df[FEATURE_COLS].values
    y = feat_df["user_id"].values

    le = LabelEncoder()
    y_enc = le.fit_transform(y)

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)

    results = {}
    print(f"\n  {'Model':<20}  {'CV Accuracy':>12}  {'Std':>8}")
    print(f"  {'-'*20}  {'-'*12}  {'-'*8}")

    for name, clf in MODELS.items():
        scores = cross_val_score(clf, X_scaled, y_enc,
                                  cv=cv, scoring="accuracy", n_jobs=-1)
        results[name] = scores
        print(f"  {name:<20}  {scores.mean()*100:>10.1f}%  ±{scores.std()*100:>5.1f}%")

    # Pick best model
    best_name = max(results, key=lambda k: results[k].mean())
    print(f"\n  Best model → {best_name}")

    # Train best model on full dataset
    best_clf = MODELS[best_name]
    best_clf.fit(X_scaled, y_enc)

    # Full-data report
    y_pred = best_clf.predict(X_scaled)
    print(f"\n{'='*60}")
    print("STEP 4 — Full-dataset evaluation (best model)")
    print(f"{'='*60}")
    report = classification_report(y_enc, y_pred,
                                    target_names=le.classes_)
    print(report)

    # Save report to text file
    report_path = os.path.join(output_dir, "emg_report.txt")
    with open(report_path, "w") as f:
        f.write(f"Best model: {best_name}\n\n")
        f.write("Cross-validation results:\n")
        for name, scores in results.items():
            f.write(f"  {name:<20}  {scores.mean()*100:.1f}% ± {scores.std()*100:.1f}%\n")
        f.write(f"\nClassification report ({best_name}):\n")
        f.write(report)
        cm = confusion_matrix(y_enc, y_pred)
        f.write(f"\nConfusion matrix:\n{cm}\n")
        f.write(f"\nClasses: {list(le.classes_)}\n")
    print(f"  Report saved → {report_path}")

    # Confusion matrix plot
    fig, ax = plt.subplots(figsize=(6, 5))
    disp = ConfusionMatrixDisplay(confusion_matrix(y_enc, y_pred),
                                   display_labels=le.classes_)
    disp.plot(ax=ax, colorbar=False, cmap="Blues")
    ax.set_title(f"Confusion Matrix — {best_name}")
    fig.tight_layout()
    cm_path = os.path.join(output_dir, "confusion_matrix.png")
    fig.savefig(cm_path, dpi=120)
    plt.close(fig)
    print(f"  Confusion matrix → {cm_path}")

    # Feature importance (RF only)
    if "Random Forest" in best_name:
        importances = best_clf.feature_importances_
        print(f"\n  Feature importances (Random Forest):")
        for feat, imp in sorted(zip(FEATURE_COLS, importances),
                                 key=lambda x: -x[1]):
            bar = "█" * int(imp * 40)
            print(f"    {feat:<6}  {imp:.3f}  {bar}")

    return best_clf, scaler, le, best_name


# ══════════════════════════════════════════════════════════════════════════════
# STEP 5 — Save model bundle
# ══════════════════════════════════════════════════════════════════════════════

def save_model(clf, scaler, le, model_name, feat_df, output_dir):
    print(f"\n{'='*60}")
    print("STEP 5 — Saving model bundle")
    print(f"{'='*60}")

    bundle = {
        "model":        clf,
        "scaler":       scaler,
        "label_encoder": le,
        "model_name":   model_name,
        "feature_cols": FEATURE_COLS,
        "sample_rate":  SAMPLE_RATE,
        "window_ms":    WINDOW_MS,
        "overlap_ms":   OVERLAP_MS,
        "bandpass":     [BANDPASS_LOW, BANDPASS_HIGH],
        "notch_hz":     NOTCH_FREQ,
        "users":        list(le.classes_),
        "n_windows":    len(feat_df),
    }

    model_path = os.path.join(output_dir, "emg_model.pkl")
    joblib.dump(bundle, model_path)
    print(f"  Model saved → {model_path}")
    print(f"  Users enrolled: {list(le.classes_)}")
    print(f"  Features used : {FEATURE_COLS}")
    print(f"  Model type    : {model_name}")

    return model_path


# ══════════════════════════════════════════════════════════════════════════════
# Main
# ══════════════════════════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="EMG Authentication — feature extraction + model training")
    parser.add_argument("--csv",    required=True,
                        help="Path to emg_data.csv from the collector")
    parser.add_argument("--out",    default=".",
                        help="Output directory (default: current folder)")
    parser.add_argument("--save-features", action="store_true",
                        help="Also save emg_features.csv for inspection")
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)

    # Run pipeline
    df       = load_data(args.csv)
    feat_df  = extract_all_features(df)

    if args.save_features:
        feat_path = os.path.join(args.out, "emg_features.csv")
        feat_df.to_csv(feat_path, index=False)
        print(f"\n  Feature matrix saved → {feat_path}")

    clf, scaler, le, best_name = train_and_evaluate(feat_df, args.out)
    model_path = save_model(clf, scaler, le, best_name, feat_df, args.out)

    print(f"\n{'='*60}")
    print("  DONE")
    print(f"{'='*60}")
    print(f"  Next step: use emg_model.pkl in your authentication script")
    print(f"  Run:  python emg_auth.py --model {model_path}\n")


if __name__ == "__main__":
    main()