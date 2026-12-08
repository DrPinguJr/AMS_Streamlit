"""Regenerate the synthetic sample files: python -m QuickHR.roster_importer.samples.make_samples"""

from __future__ import annotations

import csv
from pathlib import Path

from QuickHR.roster_importer.synthetic import SAMPLE_DIRECTORY, build_roster, sample_cells

HERE = Path(__file__).resolve().parent


def main() -> None:
    (HERE / "synthetic_roster.xlsx").write_bytes(build_roster(sample_cells()))
    with open(HERE / "synthetic_directory.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Staff ID", "Full Name"])
        writer.writerows(SAMPLE_DIRECTORY)
    print("Wrote", HERE / "synthetic_roster.xlsx", "and", HERE / "synthetic_directory.csv")


if __name__ == "__main__":
    main()
