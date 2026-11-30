# Collect the Jetson measurements

Use a trusted dealer workstation and two Jetson Orin Nano boards on Ethernet. The drone requires Jetson Linux R35.5.0, OP-TEE and its INA3221 power sensor. Clone the artifact into `~/Obscura-artifact` and install the root `requirements.txt` in a virtual environment on each machine. The boards can use their system Python 3.8. In each terminal activate the environment, then run the commands below from `~/Obscura-artifact/jetson`. Install `opencv-python-headless==4.10.0.84` on the dealer and drone for SFace.

## Set up the drone

```bash
(cd prebuilt && sha256sum -c SHA256SUMS)
mkdir -p build
cp -r prebuilt/bridge.so prebuilt/heap-probe build/
sudo install -m 0644 prebuilt/ta/*.ta prebuilt/heap-probe/ta/*.ta /lib/optee_armtz/
./build.sh plain
python -c 'from run import Session; s=Session(False); s.close(); print("Hardware TA opened")'
```

The drone user needs access to `/dev/tee0`. Grant the user's group read access to the power sensor for this boot:

```bash
for label in /sys/class/hwmon/hwmon*/in*_label; do
    if [ "$(sudo cat "$label")" = VDD_IN ]; then
        ch=$(basename "$label" _label)
        dir=$(dirname "$label")
        sudo chgrp "$(id -gn)" "$label" "$dir/${ch}_input" "$dir/curr${ch#in}_input"
        sudo chmod g+r "$label" "$dir/${ch}_input" "$dir/curr${ch#in}_input"
    fi
done
```

The supplied binaries target NVIDIA's R35.5.0 development signing configuration. To rebuild, set `TA_DEV_KIT_DIR` to the matching ARM64 OP-TEE SDK with float and heap statistics enabled, `OPTEE_CLIENT_EXPORT` to the libteec include/lib prefix, and `CROSS_COMPILE` to the AArch64 toolchain prefix. Run `./build.sh jetson` and `./build.sh heap-probe`. Deploy the bridges and signed TAs from `build/` in the same layout. [NVIDIA OP-TEE build guide](https://docs.nvidia.com/jetson/archives/r35.5.0/DeveloperGuide/SD/Security/OpTee.html)

## Table 4. Verify stored embeddings

**Dealer.** Set `DRONE` and `WD` to the boards’ SSH destinations. Commission a fresh drone once in a trusted environment. For an already commissioned drone, set `KEY` to its matching dealer key and skip key generation and import.

```bash
umask 077
mkdir -p lab
KEY="$PWD/lab/dealer.key"
python setup_slot.py keygen "$KEY"
ssh "$DRONE" 'cd ~/Obscura-artifact/jetson && ../.venv/bin/python run.py --commission /dev/stdin' < "$KEY"
```

Generate fresh material for both roles. Use a new trial name for each full run.

```bash
TRIAL=paper-01
mkdir -m 700 "lab/$TRIAL"
python ../obscura-protocol/dealer.py jetson "$KEY" "lab/$TRIAL/roles"
REMOTE="Obscura-artifact/jetson/lab/$TRIAL"
ssh "$DRONE" "mkdir -p -m 700 '$REMOTE'"
ssh "$WD" "mkdir -p -m 700 '$REMOTE'"
scp "lab/$TRIAL/roles/drone.pkl" "$DRONE:$REMOTE/"
scp "lab/$TRIAL/roles/wd.pkl" "$WD:$REMOTE/"
```

**Boards.** In both shells set `TRIAL=paper-01`, and set `DRONE_IP` and `WD_IP` to the boards' Ethernet addresses. Start the WD first and wait for `WD ready`. The two boards use TCP ports 61753 (drone) and 61754 (WD).

```bash
# WD
python verify.py wd "lab/$TRIAL/wd.pkl" --lan "$WD_IP" "$DRONE_IP"

# Drone
OUT="$PWD/../results/$TRIAL"
mkdir -p "$OUT"
python verify.py drone "lab/$TRIAL/drone.pkl" "$OUT" --lan "$DRONE_IP" "$WD_IP"
python report.py "$OUT/lan-groups.sqlite" "$OUT/summary.csv"
python protocol_heap.py "$OUT/protocol-heap.json"
python tables.py protocol "$OUT/lan-groups.sqlite" "$OUT"
```

The three settings are Obscura, TEE masking and probe norm, and TEE masking with reconstruction and decision. A full run verifies 15,276 decisions. To resume interrupted verification, generate fresh role files for both boards, retain the WD spent-slot journal, and give the drone its existing results directory.

## Table 5. Extract SFace embeddings

**Dealer and drone.** Obtain the same public images on both machines:

```bash
IMAGES="$HOME/Obscura-artifact/ppface"
python fetch_images.py probes --dest "$IMAGES"
python fetch_images.py lfw --dest "$IMAGES"
```

**Dealer.** Prepare the authenticated frames and copy them to the drone. Allow several GB of disk space.

```bash
python extract.py prepare "$KEY" "$IMAGES" "lab/$TRIAL/frames-1.sqlite" --attempts 1
scp "lab/$TRIAL/frames-1.sqlite" "$DRONE:$REMOTE/"
```

**Drone.** With the verification run finished:

```bash
python extract.py run "$OUT/sface-splits.sqlite" "$IMAGES" "lab/$TRIAL/frames-1.sqlite"
python tables.py sface "$OUT/sface-splits.sqlite" "$OUT"
```

If probes need fresh frames, copy the closed `sface-splits.sqlite` back to the dealer. Repeat `prepare` with a new delivery filename, `--retry-from /path/to/sface-splits.sqlite` and `--attempts 3`. Copy the new delivery to the drone and repeat `run` against the same results database. The complete table covers 2,984 matched probe observations with valid full-extraction energy in both Linux and OP-TEE.
