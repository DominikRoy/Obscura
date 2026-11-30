# Obscura paper artifact

## Reproduce Tables 4 and 5

On Linux with Python 3.11:

```bash
git clone --single-branch --branch artifact https://github.com/DominikRoy/Obscura.git Obscura-artifact
cd Obscura-artifact
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./scripts/reproduce.sh
```

The script checks the published Jetson measurements and verifies all 15,276 protocol decisions. Both statistics checks should print **OK**. The LaTeX files are `results/paper/protocol-all-splits.tex` (verification from stored embeddings) and `results/paper/sface-all-splits.tex` (face preparation and SFace inference).

## Run the code

- **Local check.** Run `./scripts/smoke.sh` in the active environment. It builds the native trusted-application test library and runs 27 verifications with two local processes. Ubuntu build dependencies are `build-essential` and `libssl-dev`.
- **Original Obscura (T1/T2).** Run `python obscura-protocol/dealer.py`, then `python obscura-protocol/obscura.py 0` and `python obscura-protocol/obscura.py 1` in separate terminals. The defaults in [common/constants.py](common/constants.py) use D1 on loopback. For two devices, set both addresses there and copy each role's generated `data/64/offline.pklROLE-*` files to the matching host. [Cheng’s comparison driver](obscura-protocol/cheng.py) uses the same role arguments and dealer format.
- **Collect new Jetson measurements (T3).** Follow [Jetson setup and commands](jetson/README.md). The two entry points are [verify.py](jetson/verify.py) for the three protocols and [extract.py](jetson/extract.py) for SFace.

Obscura builds on [CondEval](https://github.com/nann-cheng/CondEval). The bundled model is [OpenCV Zoo SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface).
