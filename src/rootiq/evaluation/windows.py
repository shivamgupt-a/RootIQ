"""Known-onset experiment windows. The onset belongs to the harness, never the model."""

import pandas as pd


def incident_windows(frame, onset, protocol):
    normal_start = onset - pd.Timedelta(minutes=protocol["normal_check_minutes"])
    reference_start = normal_start - pd.Timedelta(minutes=protocol["reference_minutes"])
    post_end = onset + pd.Timedelta(minutes=protocol["post_minutes"])
    if frame.index.min() > reference_start or frame.index.max() < post_end:
        raise ValueError("Incident cannot cover the declared observation protocol.")
    windows = [(reference_start, normal_start), (normal_start, onset), (onset, post_end)]
    return tuple(frame.loc[(frame.index >= start) & (frame.index < end)] for start, end in windows)
