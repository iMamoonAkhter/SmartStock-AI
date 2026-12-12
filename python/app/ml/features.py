"""Calendar-day features and fixed-origin recursive seven-day inference."""

import math
from datetime import date, timedelta

import numpy as np

from app.ml.data import DatasetError

FEATURE_NAMES = ["weekday", "month", "year", "day_of_month", "weekend", "month_start", "month_end",
                 "series_code", "entity_code", "group_code", "lag_1", "lag_7", "lag_14", "lag_28",
                 "mean_7", "std_7", "mean_14", "std_14", "mean_28", "std_28"]
BASELINES = ("last_observed", "moving_average_7", "seasonal_naive_7")


def fit_encoders(frame, origin: date) -> dict:
    past = frame.loc[frame.date <= origin]
    return {column: {value: index for index, value in enumerate(sorted(past[column].unique()))}
            for column in ("series_id", "entity", "group")}


def feature_row(day: date, history: dict[date, float], identity: dict, encoders: dict) -> list[float]:
    # Callers may pass a larger dictionary; future/current values are deliberately
    # inaccessible. Missing calendar days stay NaN, never fabricated zero.
    values = [float(day.weekday()), float(day.month), float(day.year), float(day.day), float(day.weekday() >= 5),
              float(day.day == 1), float((day + timedelta(days=1)).month != day.month)]
    values.extend(float(encoders[column].get(identity[column], -1)) for column in ("series_id", "entity", "group"))
    values.extend(float(history.get(day - timedelta(days=lag), math.nan)) for lag in (1, 7, 14, 28))
    for window in (7, 14, 28):
        observed = [history[day - timedelta(days=offset)] for offset in range(1, window + 1)
                    if day - timedelta(days=offset) in history]
        values.extend([float(np.mean(observed)), float(np.std(observed, ddof=0))] if observed else [math.nan, math.nan])
    return values


def training_matrix(frame, origin: date, encoders: dict):
    x, y = [], []
    counts = {}
    for key, group in frame.loc[frame.date <= origin].groupby("series_id", sort=True):
        history = dict(zip(group.date, group.target, strict=True))
        identity = {column: str(group.iloc[0][column]) for column in ("series_id", "entity", "group")}
        counts[key] = 0
        for row in group.itertuples():
            # A genuine contiguous 28-day feature window is required for fit.
            if not all(row.date - timedelta(days=offset) in history for offset in range(1, 29)):
                continue
            x.append(feature_row(row.date, history, identity, encoders))
            y.append(float(row.target))
            counts[key] += 1
    return np.asarray(x, dtype=np.float64).reshape((-1, len(FEATURE_NAMES))), np.asarray(y, dtype=np.float64), counts


def recursive_forecast(frame, origin: date, *, candidate: str, model=None, encoders=None, horizon: int = 7) -> dict:
    if horizon != 7:
        raise DatasetError("Only fixed-origin seven-calendar-day evaluation is implemented.")
    forecasts = {}
    for key, group in frame.loc[frame.date <= origin].groupby("series_id", sort=True):
        history = dict(zip(group.date, group.target, strict=True))
        if not history:
            raise DatasetError("A forecast series has no observations at the common origin.")
        last = float(history[max(history)])
        observed_week = [history[origin - timedelta(days=offset)] for offset in range(7)
                         if origin - timedelta(days=offset) in history]
        average = float(np.mean(observed_week)) if observed_week else last
        identity = {column: str(group.iloc[0][column]) for column in ("series_id", "entity", "group")}
        forecasts[key] = {}
        for step in range(1, horizon + 1):
            day = origin + timedelta(days=step)
            if candidate == "last_observed":
                prediction = last
            elif candidate == "moving_average_7":
                # Fixed mean of observed dates within the seven calendar days
                # ending at origin; it never moves over future actual labels.
                prediction = average
            elif candidate == "seasonal_naive_7":
                prediction = float(history.get(day - timedelta(days=7), last))
            elif candidate == "xgboost":
                if model is None or encoders is None:
                    raise DatasetError("XGBoost needs a trained model and frozen past-only encoders.")
                row = np.asarray([feature_row(day, history, identity, encoders)], dtype=np.float64)
                prediction = float(model.predict(row)[0])
            else:
                raise DatasetError("Unsupported forecasting candidate.")
            if not math.isfinite(prediction):
                raise DatasetError("A forecasting candidate produced a nonfinite value.")
            prediction = max(0.0, prediction)
            forecasts[key][day] = prediction
            history[day] = prediction  # Every later step sees predictions, not hidden actuals.
    return forecasts
