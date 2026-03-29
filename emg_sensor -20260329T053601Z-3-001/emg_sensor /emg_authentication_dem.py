import argparse
import sys
import time
import numpy as np
import joblib
import serial
from scipy.signal import butter, sosfilt, iirnotch, tf2sos

WINDOW_SAMPLES   = 250
STEP_SAMPLES     = 125
CONFIDENCE_FLOOR = 0.60
ADC_MAX          = 4095
COLLECT_SECONDS  = 3.0
BAUD_RATE        = 115200


def build_filters(fs, bp_low, bp_high, notch_hz):
    bp_sos    = butter(4, [bp_low, bp_high], btype="bandpass", fs=fs, output="sos")
    nb, na    = iirnotch(notch_hz, Q=30, fs=fs)
    notch_sos = tf2sos(nb, na)
    return bp_sos, notch_sos


def extract_features(w):
    abs_w = np.abs(w)
    return np.array([
        np.sqrt(np.mean(w ** 2)),
        np.mean(abs_w),
        np.var(w),
        np.max(abs_w),
        np.sum(np.diff(np.sign(w)) != 0) / len(w),
        np.sum(np.abs(np.diff(w))),
        np.mean(np.abs(w - np.mean(w))),
    ])


def read_signal(port, baud, duration):
    samples = []
    target  = int(1000 * duration)
    ser     = serial.Serial(port, baud, timeout=0.1)
    time.sleep(0.5)
    ser.reset_input_buffer()
    sys.stdout.write("  Collecting and analyzing signal")
    sys.stdout.flush()
    t0 = time.time()
    while len(samples) < target:
        line = ser.readline().decode("utf-8", errors="ignore").strip()
        if not line:
            continue
        try:
            samples.append((int(line) / ADC_MAX) * 2 - 1)
            if time.time() - t0 > len(samples) / 1000 * 1.2:
                sys.stdout.write(".")
                sys.stdout.flush()
        except ValueError:
            continue
    ser.close()
    print()
    return np.array(samples[:target])


def classify(signal, bundle):
    bp_sos, notch_sos = build_filters(
        bundle["sample_rate"], *bundle["bandpass"], bundle["notch_hz"]
    )
    filtered = sosfilt(notch_sos, sosfilt(bp_sos, signal))

    rows, start = [], 0
    while start + WINDOW_SAMPLES <= len(filtered):
        rows.append(extract_features(filtered[start:start + WINDOW_SAMPLES]))
        start += STEP_SAMPLES

    if not rows:
        return None, 0.0

    X      = bundle["scaler"].transform(np.vstack(rows))
    proba  = bundle["model"].predict_proba(X)
    votes  = [np.argmax(p) for p in proba if p.max() >= CONFIDENCE_FLOOR]

    if not votes:
        return None, 0.0

    from collections import Counter
    winner = Counter(votes).most_common(1)[0][0]
    conf   = sum(1 for v in votes if v == winner) / len(votes)
    return bundle["label_encoder"].inverse_transform([winner])[0], conf


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--port",  required=True)
    parser.add_argument("--user",  required=True)
    args = parser.parse_args()

    bundle = joblib.load(args.model)
    claimed = args.user.strip()

    print(f"\n  EMG Biometric Authentication System")
    print()
    print(f"  Model    : {bundle['model_name']}")
    print(f"  Users    : {bundle['users']}")
    print()

    input("  Place electrodes and press ENTER to begin.")
    print()

    signal = read_signal(args.port, BAUD_RATE, COLLECT_SECONDS)
    print()

    predicted, confidence = classify(signal, bundle)

    if predicted is None:
        print("  Result   : FAILED — signal too weak or noisy")
        sys.exit(1)

    print(f"  User     : {claimed}")
    print(f"  Predicted: {predicted}")
    print(f"  Confidence: {confidence:.1%}")
    print()

    if predicted == claimed:
        print("  Result   : AUTHENTICATION SUCCESSFUL")
        print("  Access   : Granted")
    else:
        print("  Result   : AUTHENTICATION FAILED")
        print("  Reason   : Biometric mismatch")
        print("  Access   : Denied")

    print()


if __name__ == "__main__":
    main()
