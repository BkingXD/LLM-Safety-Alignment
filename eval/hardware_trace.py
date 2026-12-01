"""Persist measured CUDA peaks with each committed local result."""

PEAK_FIELDS = ("sampled_peak_board_bytes", "peak_allocated_bytes", "peak_reserved_bytes")


def sampled_peaks(meter, torch):
    return {
        "sampled_peak_board_bytes": meter.peak,
        "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
        "peak_reserved_bytes": torch.cuda.max_memory_reserved(),
    }


def include_committed_peaks(summary, rows):
    for row in rows:
        if "hardware_peaks" in row:
            for key in PEAK_FIELDS:
                summary[key] = max(summary[key], row["hardware_peaks"][key])
    return summary
