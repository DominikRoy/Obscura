"""The three labeled pair lists used for the paper."""

from A.oracle import ROOT

SPLITS = {
    "lfw1": ("veri_test1.txt", "new_emb1.txt", "lfw", 1000),
    "drone9": (
        "veri_balanced_cosine9sface.txt",
        "embeddings_droneface_raw_sface9.txt",
        "droneface",
        2728,
    ),
    "drone11": (
        "veri_balanced_cosine11sface.txt",
        "embeddings_droneface_raw_sface11.txt",
        "droneface",
        1364,
    ),
}

def pair_rows(dataset):
    pair_file, _, _, expected = SPLITS[dataset]
    rows = [
        line.split()[:3]
        for line in (ROOT / "data" / pair_file).read_text().splitlines()
    ]
    if len(rows) != expected or any(
        label not in ("0", "1") or not probe.startswith("../")
        for label, _, probe in rows
    ):
        raise ValueError(f"Unexpected input in {pair_file}")
    return rows
