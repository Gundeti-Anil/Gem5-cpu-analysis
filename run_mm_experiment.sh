
set -euo pipefail


GEM5=${GEM5:-./build/ARM/gem5.opt}                                  
SEPY=${SEPY:-configs/deprecated/example/se.py}                     
BIN=${BIN:-/tmp/mm.aarch64}                                          
N=${N:-192}                                                          
CPUS_ENV=${CPUS:-""}                                                 
MEMS_ENV=${MEMS:-""}                                                
OUTCSV=${OUTCSV:-mm_results.csv}


die(){ echo "ERROR: $*" >&2; exit 1; }
have(){ command -v "$1" >/dev/null 2>&1; }


[[ -x "$GEM5" ]] || die "gem5 binary not found/executable: $GEM5"
[[ -f "$SEPY" ]] || die "se.py not found at $SEPY"
have python3 || die "python3 is required"
if [[ ! -f "$BIN" ]]; then
  have aarch64-linux-gnu-gcc || die "Need aarch64 cross-compiler: apt-get install -y gcc-aarch64-linux-gnu"
fi


if [[ ! -f "$BIN" ]]; then
  echo "[build] Compiling Matrix-Matrix binary -> $BIN"
  cat >/tmp/mm.c <<'C'
#include <stdio.h>
#include <stdlib.h>
int main(int argc,char**argv){
  int N=(argc>1)?atoi(argv[1]):192;
  double *A=calloc((size_t)N*(size_t)N,sizeof(double));
  double *B=calloc((size_t)N*(size_t)N,sizeof(double));
  double *C=calloc((size_t)N*(size_t)N,sizeof(double));
  if(!A||!B||!C){ fprintf(stderr,"alloc fail\n"); return 1; }
  for (long i=0;i<(long)N*(long)N;i++){ A[i]=1.0; B[i]=2.0; }
  for (int i=0;i<N;i++){
    for (int k=0;k<N;k++){
      double a=A[(size_t)i*(size_t)N+k];
      for (int j=0;j<N;j++)
        C[(size_t)i*(size_t)N+j]+=a*B[(size_t)k*(size_t)N+j];
    }
  }
  printf("N=%d  C[0]=%.1f  C[last]=%.1f\n",N,C[0],C[(size_t)N*(size_t)N-1]);
  free(A); free(B); free(C); return 0;
}
C
  aarch64-linux-gnu-gcc -O2 -static -o "$BIN" /tmp/mm.c
fi


if [[ -n "$CPUS_ENV" ]]; then
  read -r -a CPUS <<<"$CPUS_ENV"
else
 
  CPUS=(AtomicSimpleCPU TimingSimpleCPU O3CPU MinorCPU)
fi


FREQS=()
for mhz in $(seq 600 200 3300); do FREQS+=("${mhz}MHz"); done


LIST_FILE=$(mktemp)
if "$GEM5" "$SEPY" --list-mem-types >"$LIST_FILE" 2>/dev/null; then
  
  CANDIDATES=(DDR3_1600_8x8 DDR3_2133_8x8 DDR4_2400_8x8 DDR5_4400_4x8 DDR5_6400_4x8 SimpleMemory)
  AVAIL=$(tr -cd '[:alnum:]_ \n{}:,.-' < "$LIST_FILE" | tr ' ,{}' '\n' | grep -E '^[A-Za-z0-9_]+$' | sort -u)
  MEMS=()
  for m in "${CANDIDATES[@]}"; do
    if echo "$AVAIL" | grep -qx "$m"; then MEMS+=("$m"); fi
  done
  [[ ${#MEMS[@]} -gt 0 ]] || MEMS=(SimpleMemory)
else
  echo "[warn] Could not list mem types; falling back to DDR3 & DDR4."
  MEMS=(DDR3_1600_8x8 DDR4_2400_8x8)
fi
rm -f "$LIST_FILE"


if [[ -n "$MEMS_ENV" ]]; then
  MEMS=()
  read -r -a MEMS <<<"$MEMS_ENV"
fi

echo "[config] GEM5=$GEM5"
echo "[config] CPUS=${CPUS[*]}"
echo "[config] FREQS=${FREQS[*]}"
echo "[config] MEMS=${MEMS[*]}"
echo "cpu,clock,mem,sim_seconds,ipc,cpi,sim_ticks,sim_insts,outdir" > "$OUTCSV"

# --- Run the sweep ---
for cpu in "${CPUS[@]}"; do
  for clk in "${FREQS[@]}"; do
    for mem in "${MEMS[@]}"; do
      out="m5out_${cpu}_${clk}_${mem}"
      echo "[run] $cpu @ $clk / $mem -> $out"
      rm -rf "$out"
      "$GEM5" --outdir="$out" "$SEPY" \
        -c "$BIN" -o "$N" \
        --cpu-type="$cpu" \
        --caches --l2cache \
        --l1i_size=32kB --l1d_size=32kB --l2_size=1MB \
        --cpu-clock="$clk" \
        --mem-type="$mem" --mem-size=1GB

      s="$out/stats.txt"
      
      sim_seconds=$(grep -m1 -E '^(sim_seconds|simSeconds)\b' "$s" | awk '{print $2}' || true)
      sim_ticks=$(grep -m1 -E '^(sim_ticks|simTicks)\b' "$s" | awk '{print $2}' || true)
      sim_insts=$(grep -m1 -E '^(sim_insts|simInsts)\b' "$s" | awk '{print $2}' || true)
  
      ipc=$(grep -m1 '^system\.cpu\.ipc\b' "$s" | awk '{print $2}' || true)
      [[ -n "$ipc" ]] || ipc=$(grep -m1 '\bipc\b' "$s" | awk '{print $2}' || true)
      cpi=$(grep -m1 '^system\.cpu\.cpi\b' "$s" | awk '{print $2}' || true)
      [[ -n "$cpi" ]] || cpi=$(grep -m1 '\bcpi\b' "$s" | awk '{print $2}' || true)

     
      if [[ -z "${sim_seconds:-}" && -n "${sim_ticks:-}" ]]; then
        sim_seconds=$(python3 - <<PY
t=float("$sim_ticks"); print(t/1e12)
PY
)
      fi
      echo "$cpu,$clk,$mem,$sim_seconds,$ipc,$cpi,$sim_ticks,$sim_insts,$out" >> "$OUTCSV"
      echo "  -> sim_seconds=$sim_seconds  ipc=${ipc:-NA}  cpi=${cpi:-NA}"
    done
  done
done

echo "[done] wrote $OUTCSV"


python3 - <<'PY' || {
  echo "[plot] matplotlib missing. Installing system package..."
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update && apt-get install -y python3-matplotlib >/dev/null 2>&1 || true
    python3 - <<'PY'
import csv, os, sys
try:
    import matplotlib.pyplot as plt
except Exception as e:
    print("[plot] matplotlib still not available; skipping plots.", e)
    sys.exit(0)

csv_file = "mm_results.csv"
if not os.path.exists(csv_file):
    print("[plot] mm_results.csv not found; nothing to plot.")
    sys.exit(0)

from collections import defaultdict
def parse_clock(c):
    c = (c or "").strip()
    if c.endswith("GHz"): return float(c[:-3])
    if c.endswith("MHz"): return float(c[:-3]) / 1000.0
    try: return float(c)
    except: return None

data = defaultdict(lambda: defaultdict(list))   # data[cpu][mem] -> [(GHz, sec)]
with open(csv_file) as f:
    for row in csv.DictReader(f):
        cpu, mem, clk, secs = row["cpu"], row["mem"], row["clock"], row["sim_seconds"]
        if not cpu or not mem or not clk or not secs: 
            continue
        ghz = parse_clock(clk)
        try:
            sec = float(secs)
        except:
            continue
        if ghz is not None:
            data[cpu][mem].append((ghz, sec))

os.makedirs("plots", exist_ok=True)
made = 0
for cpu, by_mem in data.items():
    if not by_mem: continue
    import matplotlib.pyplot as plt
    plt.figure()
    for mem, pts in by_mem.items():
        pts.sort(key=lambda x:x[0])
        xs=[p[0] for p in pts]; ys=[p[1] for p in pts]
        plt.plot(xs, ys, marker='o', label=mem)
    plt.xlabel("CPU clock (GHz)")
    plt.ylabel("sim_seconds (lower is better)")
    plt.title(f"Matrix Multiply — sim_seconds vs clock — {cpu}")
    plt.legend()
    plt.grid(True, linestyle='--', alpha=0.4)
    out=f"plots/sim_seconds_vs_clock_{cpu}.png"
    plt.savefig(out, bbox_inches="tight")
    print("[plot] Saved", out)
    made += 1

if made==0:
    print("[plot] No curves were generated (empty data).")
PY
  else
    echo "[plot] No apt-get available; skipping auto-install."
  fi
  exit 0
}
import csv, os
import matplotlib.pyplot as plt
from collections import defaultdict

csv_file = "mm_results.csv"
if not os.path.exists(csv_file):
    print("[plot] mm_results.csv not found; nothing to plot.")
    raise SystemExit

def parse_clock(c):
    c = (c or "").strip()
    if c.endswith("GHz"): return float(c[:-3])
    if c.endswith("MHz"): return float(c[:-3]) / 1000.0
    try: return float(c)
    except: return None

data = defaultdict(lambda: defaultdict(list))   # data[cpu][mem] -> [(GHz, sec)]
with open(csv_file) as f:
    for row in csv.DictReader(f):
        cpu, mem, clk, secs = row["cpu"], row["mem"], row["clock"], row["sim_seconds"]
        if not cpu or not mem or not clk or not secs: 
            continue
        ghz = parse_clock(clk)
        try:
            sec = float(secs)
        except:
            continue
        if ghz is not None:
            data[cpu][mem].append((ghz, sec))

os.makedirs("plots", exist_ok=True)
made = 0
for cpu, by_mem in data.items():
    if not by_mem: continue
    plt.figure()
    for mem, pts in by_mem.items():
        pts.sort(key=lambda x:x[0])
        xs=[p[0] for p in pts]; ys=[p[1] for p in pts]
        plt.plot(xs, ys, marker='o', label=mem)
    plt.xlabel("CPU clock (GHz)")
    plt.ylabel("sim_seconds (lower is better)")
    plt.title(f"Matrix Multiply — sim_seconds vs clock — {cpu}")
    plt.legend()
    plt.grid(True, linestyle='--', alpha=0.4)
    out=f"plots/sim_seconds_vs_clock_{cpu}.png"
    plt.savefig(out, bbox_inches="tight")
    print("[plot] Saved", out)
    made += 1

if made==0:
    print("[plot] No curves were generated (empty data).")
PY
