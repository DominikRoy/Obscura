# Obscura paper artifact

This branch contains the original two-party face-verification protocol and the Jetson experiments for Tables 4 and 5. The quickest review is to regenerate both tables from the recorded hardware observations. A native test executes the dealer and both online roles. Two Jetson boards are required to collect new hardware measurements.

## 1. Reproduce the paper tables on a Linux workstation

With Git, Bash, gzip, coreutils and Python 3.11 (with venv) installed, run:

```bash
git clone --single-branch --branch artifact https://github.com/DominikRoy/Obscura.git Obscura-artifact
cd Obscura-artifact
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./scripts/reproduce.sh
```

The script reads the compressed Jetson observations in `measurements/`, verifies the input checksums, recomputes all decisions and integrates the saved drone power samples. Expected output includes **15,276 distinct verified rows**, **15,276 with batch energy**, and **OK** for both statistics CSVs. It writes `results/paper/protocol-all-splits.tex`, `results/paper/sface-all-splits.tex`, and their statistics. The two LaTeX files can be included directly with `\input`. Pass an output directory to the script to choose another destination.

| Paper dataset | Pairs per verification method | Distinct SFace probes |
| --- | ---: | ---: |
| D1 (LFW) | 1,000 | 938 |
| Full D2 (DroneFace) | 2,728 | 1,364 |
| D2-1 (easier DroneFace subset) | 1,364 | 682 |

Table 4 starts with stored embeddings. Each pair runs through all three settings. Table 5 starts with decoded pixels and ends when the 128-dimensional embedding is ready. Each distinct probe is measured in Linux and in OP-TEE within its list. The D2-1 probes also appear in full D2. The confidence intervals are within-run bootstrap intervals. Energy is whole-drone-module input. Heap is peak TA allocator use. LAN endpoints in the published observation metadata are identified by role.

## 2. Run the protocol locally

Install a C compiler and OpenSSL development headers (on Ubuntu, `sudo apt install build-essential libssl-dev`). With the virtual environment active:

```bash
./scripts/smoke.sh
```

This builds the native TA test shim, runs its grouped-command checks, generates fresh role files, and runs the drone and WD as separate TNO processes on loopback ports 61753 and 61754. The final line is **27 native two-party verifications passed** (three pairs, three lists, three settings). Hardware timing and energy come from the two-board experiment below.

For the original T1/T2 implementation, the two entry points are `obscura-protocol/dealer.py` and `obscura-protocol/obscura.py`. From the checkout root, generate the D1 fixtures with `python obscura-protocol/dealer.py`, then run `python obscura-protocol/obscura.py 0` and `python obscura-protocol/obscura.py 1` in separate terminals. The defaults in `common/constants.py` select 1,000 D1 pairs on loopback. For two hosts set the two IPs in that file and transfer only each host's corresponding `offline.pkl0-*` or `offline.pkl1-*` dealer files into its `data/64/`. Use `cheng.py` for the comparison scheme and the `*_energy.py ROLE INDEX` drivers for individual pairs. To select full D2 or D2-1 for these original drivers, set the bank and pair-list paths in `common/constants.py` to the matching DroneFace files ending in `9` or `11`, set `BENCHMARK_TESTS_AMOUNT` to 2728 or 1364 respectively and use `THRESHOLD_TAU_SQUARE = 0.062476` before the dealer and both parties run. The T3 driver selects all three lists automatically. Each new experiment needs fresh dealer material. The released hardware observations in section 1 cover T3.

## 3. Collect new T3 measurements

**Machines.** Use a trusted dealer workstation and two Jetson Orin Nano devices on an Ethernet LAN. The drone uses Jetson Linux R35.5.0 (JetPack 5.1.3), OP-TEE, libteec and the INA3221 power sensor. The WD runs only the Python role. Clone this same branch into `~/Obscura-artifact` on each machine. Create and activate a venv as above on each (the Jetson system Python is 3.8). Install `opencv-python-headless==4.10.0.84` with pip on the dealer and drone for the camera experiment. On Ubuntu, `python3-venv` supplies venv and `build-essential` supplies the C compiler.

**Drone setup.** Run the following from `~/Obscura-artifact/jetson_benchmark/experiments`. The release includes the two ARM64 bridges and signed TAs for NVIDIA’s development signing configuration. An installation that uses its own TA signing key needs the source build described at the end.

```bash
cat /etc/nv_tegra_release
ls -l /dev/tee0
pgrep -ax tee-supplicant
(cd prebuilt && sha256sum -c SHA256SUMS)
mkdir -p build
cp -r prebuilt/bridge.so prebuilt/heap-probe build/
sudo install -m 0644 prebuilt/ta/*.ta prebuilt/heap-probe/ta/*.ta /lib/optee_armtz/
./build.sh plain
python -c 'from run import Session; s=Session(False); s.close(); print("Hardware TA opened")'
```

The experiment user needs read/write access to `/dev/tee0`. If needed, use the group established by the board administrator for that device. To grant the experiment user's group read access to the three drone power attributes for this boot:

```bash
for label in /sys/class/hwmon/hwmon*/in*_label; do
    if [ "$(sudo cat "$label")" = VDD_IN ]; then
        channel=$(basename "$label" _label)
        dir=$(dirname "$label")
        sudo chgrp "$(id -gn)" "$label" "$dir/${channel}_input" "$dir/curr${channel#in}_input"
        sudo chmod g+r "$label" "$dir/${channel}_input" "$dir/curr${channel#in}_input"
    fi
done
python - <<'PYTHON'
import time
from ina_meter import InputRail
with InputRail() as meter:
    now = time.monotonic()
    print(meter.trace(now, now)[-1])
PYTHON
```

**Dealer and commissioning.** In the dealer shell, activate the venv, change to `~/Obscura-artifact/jetson_benchmark/experiments` and set `DRONE` and `WD` to your SSH destinations. Run on the dealer:

```bash
umask 077
mkdir -p lab
KEY="$PWD/lab/dealer.key"
python setup_slot.py keygen "$KEY"
ssh "$DRONE" 'cd ~/Obscura-artifact/jetson_benchmark/experiments && ../../.venv/bin/python run.py --commission /dev/stdin' < "$KEY"
```

Commission once, in a trusted setup environment. The TA stores the dealer key in its private persistent storage and rejects a second import. For an already commissioned drone, use its matching key on the dealer and skip these two key commands. SSH carries the key to the drone TA during commissioning. Keep its persistent copy on the dealer. The heap measurement uses a second TA UUID and its own public calibration key.

**Prepare and transfer the verification inputs.** Continue on the dealer. Set a new trial name for every full experiment. The same name must be set later in the board terminals.

```bash
TRIAL=paper-01
mkdir -m 700 "lab/$TRIAL"
python ../../obscura-protocol/dealer.py jetson "$KEY" "lab/$TRIAL/roles"
REMOTE="Obscura-artifact/jetson_benchmark/experiments/lab/$TRIAL"
ssh "$DRONE" "mkdir -p -m 700 '$REMOTE'"
ssh "$WD" "mkdir -p -m 700 '$REMOTE'"
scp "lab/$TRIAL/roles/drone.pkl" "$DRONE:$REMOTE/"
scp "lab/$TRIAL/roles/wd.pkl" "$WD:$REMOTE/"
```

**Run verification.** In both board shells, activate `~/Obscura-artifact/.venv`, change to `~/Obscura-artifact/jetson_benchmark/experiments`, set `TRIAL=paper-01`, and assign `DRONE_IP` and `WD_IP` to the boards' Ethernet IPv4 addresses. Allow TCP 61754 on the WD from the drone and 61753 on the drone from the WD.

```bash
# WD terminal: wait for "WD ready" before starting the drone
python paper/two_board.py wd "lab/$TRIAL/wd.pkl" --lan "$WD_IP" "$DRONE_IP"

# Drone terminal
OUT="$PWD/../../results/$TRIAL"
mkdir -p "$OUT"
python paper/two_board.py drone "lab/$TRIAL/drone.pkl" "$OUT" --lan "$DRONE_IP" "$WD_IP"
python paper/report.py "$OUT/lan-groups.sqlite" "$OUT/summary.csv"
python paper/protocol_heap.py "$OUT/protocol-heap.json"
python paper/split_tables.py protocol "$OUT/lan-groups.sqlite" "$OUT"
```

A full run verifies 15,276 decisions. For a connectivity-only run, add `--limit-per-split 3` to the dealer command and use a separate trial/output. The full-population reports require the unrestricted run. If verification is interrupted, generate a fresh matching pair of role deliveries and restart both roles with those files and the existing output directory. Preserve the WD spent-slot journal. The drone skips committed batches.

**Run SFace separately.** Download the public probe images on the dealer and drone from the experiment directory. Existing matching trees can also be supplied as `IMAGES`. The downloader checks the images against the digests used in the experiments. Images come from LFW and the DroneFace open dataset under their respective terms.

```bash
IMAGES="$HOME/Obscura-artifact/ppface"
python ../fetch_images.py probes --dest "$IMAGES"
python ../fetch_images.py lfw --dest "$IMAGES"
```

On the dealer, prepare fresh authenticated inputs. The delivery contains sealed frames for every distinct probe in each list. Allow several GB of free storage at both ends. A single initial attempt per probe saves space, and fresh inputs can be generated for uncovered probes.

```bash
python paper/sface_split.py prepare "$KEY" "$IMAGES" "lab/$TRIAL/frames-1.sqlite" --attempts 1
scp "lab/$TRIAL/frames-1.sqlite" "$DRONE:$REMOTE/"
```

On the drone, use the same `IMAGES`, `TRIAL` and `OUT` settings as above. Run collection after the protocol and memory experiments have finished:

```bash
python paper/sface_split.py run "$OUT/sface-splits.sqlite" "$IMAGES" "lab/$TRIAL/frames-1.sqlite"
python paper/split_tables.py sface "$OUT/sface-splits.sqlite" "$OUT"
```

If the collector reports remaining probes, transfer the **closed** output database to the dealer. Prepare a new delivery using `--retry-from`, give it a fresh filename, and rerun collection against the **same** output database. For example, on the dealer:

```bash
scp "$DRONE:Obscura-artifact/results/$TRIAL/sface-splits.sqlite" "lab/$TRIAL/previous.sqlite"
python paper/sface_split.py prepare "$KEY" "$IMAGES" "lab/$TRIAL/frames-2.sqlite" \
    --retry-from "lab/$TRIAL/previous.sqlite" --attempts 3
scp "lab/$TRIAL/frames-2.sqlite" "$DRONE:$REMOTE/"
```

On the drone repeat the two collection/report commands with the new delivery, repeating retries as necessary. The full report requires valid total energy in both environments for all 2,984 split-level observations. Short preparation stages can have limited energy coverage at 100 ms. The experiment simulates a camera using sealed public images. In OP-TEE the measured interval begins after authentication and decryption, when the pixels are in private memory. Linux and OP-TEE process matching pixels.

## Source and build map

| Component | Entry points |
| --- | --- |
| Original dealer, arithmetic, and two parties | [dealer](obscura-protocol/dealer.py), [Obscura](obscura-protocol/obscura.py), [fixed-point conversion](common/helper.py), [parameters](common/constants.py) |
| Table 4 | [dealer shares and grouping](jetson_benchmark/experiments/paper/material.py), [role files](jetson_benchmark/experiments/paper/role_pickle.py), [TNO driver](jetson_benchmark/experiments/paper/two_board.py), [online operations](jetson_benchmark/experiments/paper/compare.py) |
| Secure boundary | [Python client](jetson_benchmark/experiments/run.py), [libteec bridge](jetson_benchmark/experiments/ta/bridge.c), [TA handlers](jetson_benchmark/experiments/ta/experiment.c) |
| Table 5 | [matched probes](jetson_benchmark/experiments/paper/sface_split.py), [measured windows](jetson_benchmark/experiments/paper/sface_fresh.py), [face preparation](jetson_benchmark/experiments/camera/frame.c), [SFace kernels](jetson_benchmark/secure_sface/runtime.c) |
| Measurements | [INA3221 meter](jetson_benchmark/experiments/ina_meter.py), [protocol heap replay](jetson_benchmark/experiments/paper/protocol_heap.py), [statistics and LaTeX](jetson_benchmark/experiments/paper/split_tables.py) |

L runs verification in Linux. P moves probe masking and its squared norm into the drone TA. R also reconstructs the two comparison values and returns the final decision from the TA. Both parties still compute their shares. The protocol trials use the stored public embedding banks and measure online verification separately from enrollment, dealer setup and SFace. The two-board round trip includes WD processing. Protocol TEE time includes the calls and transitions. SFace TA time is recorded inside the handlers.

**Rebuilding the TAs.** The supplied prebuilt files support hardware reproduction without installing an SDK. To build from source on Linux x86-64, obtain the BSP sources and Bootlin GCC 9.3 toolchain from [NVIDIA R35.5.0](https://developer.nvidia.com/embedded/jetson-linux-r3550). Extract `Linux_for_Tegra/source/public/nvidia-jetson-optee-source.tbz2` from the BSP sources, then extract the inner archive. Set `OPTEE_SRC` to the resulting directory containing `optee_os/` and `optee_client/`. Set `CROSS_COMPILE` to the absolute toolchain prefix ending in `bin/aarch64-buildroot-linux-gnu-`. Install GNU make and the build prerequisites for the [NVIDIA OP-TEE development kit](https://docs.nvidia.com/jetson/archives/r35.5.0/DeveloperGuide/SD/Security/OpTee.html). From the experiment directory run:

```bash
export CROSS_COMPILE OPTEE_SRC
export PYTHON3="$(command -v python)"
python -m pip install pyelftools pycryptodome
SDK="$PWD/build/sdk"
make -C "$OPTEE_SRC/optee_os" ta_dev_kit PLATFORM=tegra PLATFORM_FLAVOR=t234 \
    O="$SDK/os" CROSS_COMPILE64="$CROSS_COMPILE" PYTHON3="$PYTHON3" CFG_TA_FLOAT_SUPPORT=y CFG_WITH_STATS=y
make -C "$OPTEE_SRC/optee_client" build-libteec O="$SDK/client" CROSS_COMPILE="$CROSS_COMPILE"
export TA_DEV_KIT_DIR="$SDK/os/export-ta_arm64" OPTEE_CLIENT_EXPORT="$SDK/export"
mkdir -p "$SDK/export/include" "$SDK/export/lib"
cp -a "$OPTEE_SRC/optee_client/public/." "$SDK/export/include/"
cp -a "$SDK/client/libteec/"libteec.so* "$SDK/export/lib/"
./build.sh jetson
./build.sh heap-probe
```

The deployable outputs are `build/bridge.so`, `build/ta/*.ta`, `build/heap-probe/bridge.so`, and `build/heap-probe/ta/*.ta`. Transfer these into the corresponding drone build directories and install both TA files as in section 3. The measured TA sources include a shared layer header required by the compiled dispatcher. The experiments here use the CPU. The runtime-ready public SFace model is supplied once in `secure_sface/generated/`. Its source is the [OpenCV Zoo SFace 2021dec FP32 model](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface). The included exporter checks the upstream ONNX digest before writing the block manifest and weights. Upstream notices accompany [SFace and OP-TEE](jetson_benchmark/secure_sface/licenses/) and the [OpenCV detector data](jetson_benchmark/experiments/camera/LICENSE.txt). The original Obscura implementation builds on [CondEval](https://github.com/nann-cheng/CondEval).
