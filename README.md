# Obscura — Privacy-Preserving Face Verification on Constrained Drones

We provide the proof-of-concept implementation of Obscura, a protocol that lets a drone and a wireless device verify a face while protecting the enrolled reference template. This artifact includes the original two-party protocol and the two OP-TEE variants evaluated on NVIDIA Jetson. You can reproduce Tables 4 and 5 on a Linux workstation or collect new measurements on two Jetson boards.

## Implementation overview

| Folder | Contents |
| --- | --- |
| [obscura-protocol/](obscura-protocol/) | The dealer generates each party’s shares. The drone and wireless device run `obscura.py`. |
| [common/](common/) and [libfss/](libfss/) | Protocol parameters, shared arithmetic and function secret sharing routines. |
| [data/](data/) | Stored face embeddings and labeled verification pairs for LFW 1, DroneFace 9 and DroneFace 11. |
| [jetson/](jetson/) | The two-board verification driver, SFace extraction and the OP-TEE trusted application. |
| [measurements/](measurements/) and [scripts/](scripts/) | Recorded Jetson measurements and scripts to reproduce the paper tables or test the protocol locally. |

## Reproduce the paper tables on Linux

1. Clone the artifact branch.

   ```bash
   git clone --single-branch --branch artifact https://github.com/DominikRoy/Obscura.git Obscura-artifact
   cd Obscura-artifact
   ```

2. Create a Python 3.11 environment and install the dependencies.

   ```bash
   python3.11 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

3. Generate the LaTeX tables from the recorded measurements.

   ```bash
   ./scripts/reproduce.sh
   ```

   The script checks all 15,276 verification records and prints `OK` for both statistics files. Table 4 (`results/paper/protocol-all-splits.tex`) reports verification from stored embeddings. Table 5 (`results/paper/sface-all-splits.tex`) reports face preparation and SFace inference on the Linux CPU and inside OP-TEE.

## Run the original Obscura protocol (Testbeds 1 and 2)

1. From the repository root, run the dealer once to generate the shares for both parties.

   ```bash
   python obscura-protocol/dealer.py
   ```

2. Open two terminals in the repository root and activate `.venv` in each. Start the drone in one terminal and the wireless device in the other.

   ```bash
   # Drone
   python obscura-protocol/obscura.py 0
   ```

   ```bash
   # Wireless device
   python obscura-protocol/obscura.py 1
   ```

   The defaults use LFW 1 and loopback. For two devices, set `BENCHMARK_IPS` in [common/constants.py](common/constants.py) on both hosts and distribute `data/64/offline.pkl0-*` to the drone and `data/64/offline.pkl1-*` to the wireless device. The [Cheng comparison driver](obscura-protocol/cheng.py) accepts the same role arguments.

## Run Obscura on NVIDIA Jetson (Testbed 3)

Jetson 1 acts as the drone and hosts the trusted application. Jetson 2 acts as the wireless device. Follow the [Jetson setup and execution instructions](jetson/README.md) to run either measurement.

- **Table 4 — Protocol verification.** The two boards run Obscura, Obscura TEE – masking, and Obscura TEE masking–reconstruction. Both TEE variants apply the dealer’s mask to the live template and compute its squared norm inside the trusted application. The last variant also reconstructs the result and makes the decision there. [Verification driver](jetson/verify.py)
- **Table 5 — SFace extraction.** The drone processes the same probe images on the Linux CPU and inside OP-TEE, from decoded pixels to the raw embedding. [Extraction driver](jetson/extract.py)

For a local check of all three protocols, install `build-essential` and `libssl-dev` on Ubuntu, then run `./scripts/smoke.sh` in the active environment. It uses a native test build of the trusted application and prints `27 native two-party verifications passed`.

Obscura builds on [CondEval](https://github.com/nann-cheng/CondEval) and uses the [OpenCV Zoo SFace model](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface).
