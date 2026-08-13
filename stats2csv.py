
import argparse, os, re, json, math, glob
from collections import defaultdict, OrderedDict

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt


CPU_PAT = re.compile(r'(O3CPU|TimingSimpleCPU|AtomicSimpleCPU|MinorCPU)', re.I)
FREQ_PAT = re.compile(r'(\d+(?:\.\d+)?)\s*MHz', re.I)
MEM_PAT  = re.compile(r'(SimpleMemory|DDR\d(?:[_-]\d+(?:[_-]\d+x\d+)?)?)', re.I)


def norm_mem(mem_raw: str) -> str:
    mem = mem_raw.upper().replace('-', '_')
    if mem.startswith('DDR'):
        return mem  # e.g., DDR5_6400_4X8 already normalized
    return 'SIMPLEMEM' if 'SIMPLE' in mem else mem

def parse_meta_from_dir(dirname: str):
    cpu_m = CPU_PAT.search(dirname)
    freq_m = FREQ_PAT.search(dirname)
    mem_m = MEM_PAT.search(dirname)

    cpu = cpu_m.group(1) if cpu_m else "UNKNOWN_CPU"
    freq_mhz = int(round(float(freq_m.group(1)))) if freq_m else None
    mem_type = norm_mem(mem_m.group(1)) if mem_m else "UNKNOWN_MEM"
    return cpu, freq_mhz, mem_type

def read_stats_txt(path: str) -> dict:
    """
    Parse gem5 stats.txt into a flat dict: {key: value}
    Ignores comment after '#', keeps last occurrence of a key.
    """
    d = {}
    if not os.path.isfile(path):
        return d
    with open(path, 'r', errors='ignore') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('-'):
                continue
            
            if '#' in line:
                line = line.split('#', 1)[0].strip()
            parts = re.split(r'\s+', line)
            if len(parts) < 2:
                continue
            key = parts[0]
            
            val_str = parts[1]
            try:
                val = float(val_str)
                if val.is_integer():
                    val = int(val)
            except Exception:
                val = val_str
            d[key] = val
    return d

def first_nonnull(*vals):
    for v in vals:
        if v is not None:
            return v
    return None

def collect_runs(root: str):
    runs = []
    for path in glob.glob(os.path.join(root, 'm5out_*')):
        if not os.path.isdir(path):
            continue
        cpu, freq_mhz, mem_type = parse_meta_from_dir(os.path.basename(path))
        stats_path = os.path.join(path, 'stats.txt')
        stats = read_stats_txt(stats_path)
        if not stats:
            # try nested
            stats = read_stats_txt(os.path.join(path, 'stats', 'stats.txt'))
        if not stats:
            
            continue

        
        ipc = first_nonnull(
            stats.get('system.cpu.ipc'),
            stats.get('system.cpu.commitStats0.ipc')
        )
        cpi = first_nonnull(
            stats.get('system.cpu.cpi'),
            stats.get('system.cpu.commitStats0.cpi')
        )
     
        sim_sec  = stats.get('simSeconds')
        host_sec = stats.get('hostSeconds')

       
        ic_miss = first_nonnull(
            stats.get('system.cpu.icache.demandMissRate::total'),
            stats.get('system.cpu.icache.overallMissRate::total'),
            stats.get('system.cpu.icache.demandMissRate::cpu.inst'),
            stats.get('system.cpu.icache.overallMissRate::cpu.inst')
        )
        dc_miss = first_nonnull(
            stats.get('system.cpu.dcache.demandMissRate::total'),
            stats.get('system.cpu.dcache.overallMissRate::total'),
            stats.get('system.cpu.dcache.demandMissRate::cpu.data'),
            stats.get('system.cpu.dcache.overallMissRate::cpu.data')
        )
        l2_miss = first_nonnull(
            stats.get('system.l2.demandMissRate::total'),
            stats.get('system.l2.overallMissRate::total')
        )

        
        dram_bw_total = first_nonnull(
            stats.get('system.mem_ctrls.dram.bwTotal::total'),
            
            (stats.get('system.mem_ctrls.dram.bytesRead::total', 0)
             + stats.get('system.mem_ctrls.dram.bytesWritten::total', 0)) / sim_sec
             if sim_sec and stats.get('system.mem_ctrls.dram.bytesRead::total') is not None else None
        )
        dram_bw_read = stats.get('system.mem_ctrls.dram.bwRead::total')
        dram_bw_wr   = stats.get('system.mem_ctrls.dram.bwWrite::total')

     
        bus_fields = [
            'system.membus.transDist::ReadResp',
            'system.membus.transDist::ReadExReq',
            'system.membus.transDist::ReadExResp',
            'system.membus.transDist::ReadSharedReq',
            'system.membus.transDist::WritebackDirty',
            'system.membus.transDist::CleanEvict',
            'system.membus.transDist::InvalidateReq',
            'system.membus.transDist::InvalidateResp',
        ]
        bus_counts = {k.split('::')[-1]: float(stats.get(k, 0)) for k in bus_fields}
        bus_total = float(stats.get('system.membus.pktCount::total', 0))

        runs.append({
            "run_dir": os.path.basename(path),
            "cpu": cpu,
            "freq_mhz": freq_mhz,
            "mem_type": mem_type,
            "simSeconds": sim_sec,
            "hostSeconds": host_sec,
            "ipc": ipc,
            "cpi": cpi,
            "icache_miss_rate": ic_miss,
            "dcache_miss_rate": dc_miss,
            "l2_miss_rate": l2_miss,
            "dram_bw_total_Bps": dram_bw_total,
            "dram_bw_read_Bps": dram_bw_read,
            "dram_bw_write_Bps": dram_bw_wr,
            "bus_total_pkts": bus_total,
            **{f"bus_{k}": v for k, v in bus_counts.items()},
        })
    return pd.DataFrame(runs)


def nice_ax(ax, xlabel=None, ylabel=None, title=None):
    ax.grid(True, which='both', alpha=0.25, linestyle='--')
    if xlabel: ax.set_xlabel(xlabel)
    if ylabel: ax.set_ylabel(ylabel)
    if title:  ax.set_title(title, pad=10)
    for spine in ["top","right"]:
        ax.spines[spine].set_visible(False)

def maybe_legend(ax, ncol=2, loc='best'):
    handles, labels = ax.get_legend_handles_labels()
    if labels:
        ax.legend(ncol=ncol, loc=loc, frameon=False)

def savefig(fig, outdir, name):
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, name)
    fig.tight_layout()
    fig.savefig(path, dpi=150, bbox_inches='tight')
    plt.close(fig)
    print(f"[OK] {name}")


def plot_runtime_ipc_cpi(df, outdir):
  
    for mem in sorted(df['mem_type'].dropna().unique()):
        sub = df[df['mem_type'] == mem].copy()
        if sub.empty: 
            continue
        sub = sub.dropna(subset=['freq_mhz']).sort_values(['cpu','freq_mhz'])
        x = sub['freq_mhz'] / 1000.0  # GHz

  
        fig, ax = plt.subplots(figsize=(7,5))
        for cpu, g in sub.groupby('cpu'):
            g = g.sort_values('freq_mhz')
            ax.plot(g['freq_mhz']/1000.0, g['simSeconds'], marker='o', label=cpu)
        nice_ax(ax, xlabel="CPU Frequency (GHz)", ylabel="Simulated Time (s)",
                title=f"Overall Performance: simSeconds vs Freq  ({mem})")
        maybe_legend(ax, ncol=2)
        savefig(fig, outdir, f"01_runtime_vs_freq__{mem}.png")

       
        fig, ax = plt.subplots(figsize=(7,5))
        for cpu, g in sub.groupby('cpu'):
            gg = g.dropna(subset=['ipc']).sort_values('freq_mhz')
            if gg.empty: 
                continue
            ax.plot(gg['freq_mhz']/1000.0, gg['ipc'], marker='o', label=cpu)
        nice_ax(ax, xlabel="CPU Frequency (GHz)", ylabel="IPC",
                title=f"Pipeline Performance: IPC vs Freq  ({mem})")
        maybe_legend(ax, ncol=2)
        savefig(fig, outdir, f"02_ipc_vs_freq__{mem}.png")

       
        fig, ax = plt.subplots(figsize=(7,5))
        for cpu, g in sub.groupby('cpu'):
            gg = g.dropna(subset=['cpi']).sort_values('freq_mhz')
            if gg.empty: 
                continue
            ax.plot(gg['freq_mhz']/1000.0, gg['cpi'], marker='o', label=cpu)
        nice_ax(ax, xlabel="CPU Frequency (GHz)", ylabel="CPI (lower is better)",
                title=f"Pipeline Performance: CPI vs Freq  ({mem})")
        maybe_legend(ax, ncol=2)
        savefig(fig, outdir, f"03_cpi_vs_freq__{mem}.png")

def plot_cache_miss_heatmaps(df, outdir):
   
    cpus = sorted(df['cpu'].dropna().unique())
    freqs = sorted(df['freq_mhz'].dropna().unique())
    mems  = sorted(df['mem_type'].dropna().unique())

    def matrix(metric):
        for cpu in cpus:
            sub = df[df['cpu']==cpu]
            if sub.empty: 
                continue
            pivot = sub.pivot_table(index='mem_type', columns='freq_mhz',
                                    values=metric, aggfunc='mean')
            if pivot.empty:
                continue
          
            pivot = pivot.reindex(index=mems, columns=freqs)
            fig, ax = plt.subplots(figsize=(1.3*len(freqs)+2, 0.45*len(mems)+2))
            im = ax.imshow(pivot.values, aspect='auto', origin='upper')
            ax.set_xticks(range(len(freqs)), labels=[f"{f/1000:.1f}" for f in freqs], rotation=0)
            ax.set_yticks(range(len(mems)), labels=mems)
            nice_ax(ax, xlabel="CPU Frequency (GHz)", ylabel="Memory Type",
                    title=f"{metric.replace('_',' ').upper()} (heatmap) — {cpu}")
            cbar = fig.colorbar(im, ax=ax)
            cbar.ax.set_ylabel(metric)
            savefig(fig, outdir, f"heatmap_{metric}__{cpu}.png")

    matrix('icache_miss_rate')
    matrix('dcache_miss_rate')
    matrix('l2_miss_rate')

def plot_l2_miss_vs_freq(df, outdir):
    
    sub = df.dropna(subset=['l2_miss_rate','freq_mhz'])
    if sub.empty:
        print("[INFO] No L2 miss rate data; skipping l2_miss plots")
        return
    for mem in sorted(sub['mem_type'].unique()):
        s = sub[sub['mem_type']==mem]
        fig, ax = plt.subplots(figsize=(7,5))
        for cpu, g in s.groupby('cpu'):
            gg = g.sort_values('freq_mhz')
            ax.plot(gg['freq_mhz']/1000.0, gg['l2_miss_rate'], marker='o', label=cpu)
        nice_ax(ax, xlabel="CPU Frequency (GHz)", ylabel="L2 Miss Rate",
                title=f"L2 Miss Rate vs Freq  ({mem})")
        maybe_legend(ax, ncol=2)
        savefig(fig, outdir, f"04_l2_miss_vs_freq__{mem}.png")

def plot_mem_bw_vs_freq(df, outdir):
    
    sub = df.dropna(subset=['dram_bw_total_Bps','freq_mhz'])
    if sub.empty:
        print("[INFO] No DRAM bandwidth; skipping DRAM bw plots")
        return
    for mem in sorted(sub['mem_type'].unique()):
        s = sub[sub['mem_type']==mem]
        fig, ax = plt.subplots(figsize=(7,5))
        for cpu, g in s.groupby('cpu'):
            gg = g.sort_values('freq_mhz')
            ax.plot(gg['freq_mhz']/1000.0, gg['dram_bw_total_Bps']/1e9, marker='o', label=cpu)
        nice_ax(ax, xlabel="CPU Frequency (GHz)", ylabel="DRAM Bandwidth (GB/s)",
                title=f"Memory Controller: DRAM BW vs Freq  ({mem})")
        maybe_legend(ax, ncol=2)
        savefig(fig, outdir, f"05_dram_bw_vs_freq__{mem}.png")

def plot_bus_transactions(df, outdir):
   
    cols = [c for c in df.columns if c.startswith('bus_') and c not in ('bus_total_pkts',)]
    if not cols:
        print("[INFO] No bus transaction data; skipping bus plots")
        return
    agg = df.groupby('mem_type')[cols].sum().sort_index()
    if agg.empty:
        return
    
    mix = agg.div(agg.sum(axis=1), axis=0) * 100.0
    fig, ax = plt.subplots(figsize=(max(7, 0.5*len(agg.index)+4), 5))
    bottom = np.zeros(len(agg.index))
    x = np.arange(len(agg.index))
    for col in cols:
        ax.bar(x, mix[col].values, bottom=bottom, label=col.replace('bus_',''))
        bottom += mix[col].values
    ax.set_xticks(x, agg.index, rotation=30, ha='right')
    nice_ax(ax, xlabel="Memory Type", ylabel="Share of transactions (%)",
            title="Bus Transaction Mix by Memory Type (aggregated)")
    maybe_legend(ax, ncol=2, loc='upper right')
    savefig(fig, outdir, "06_bus_transaction_mix_by_mem.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", help="root folder containing m5out_* directories")
    ap.add_argument("--out", default="results", help="output directory")
    args = ap.parse_args()

    df = collect_runs(args.root)
    if df.empty:
        raise SystemExit("[ERROR] No runs found (no m5out_* with stats.txt).")

    
    df = df.dropna(subset=['freq_mhz','simSeconds'])
   
    prefer_cols = [
        'run_dir','cpu','freq_mhz','mem_type',
        'simSeconds','hostSeconds','ipc','cpi',
        'icache_miss_rate','dcache_miss_rate','l2_miss_rate',
        'dram_bw_total_Bps','dram_bw_read_Bps','dram_bw_write_Bps',
        'bus_total_pkts'
    ] + [c for c in df.columns if c.startswith('bus_') and c not in ('bus_total_pkts',)]
    df = df[[c for c in prefer_cols if c in df.columns]]

    # write tidy csv
    os.makedirs(args.out, exist_ok=True)
    csv_path = os.path.join(args.out, "mm_gem5_tidy.csv")
    df.to_csv(csv_path, index=False)
    print(f"[OK] wrote {csv_path}")

    # plots
    plot_runtime_ipc_cpi(df, args.out)
    plot_cache_miss_heatmaps(df, args.out)
    plot_l2_miss_vs_freq(df, args.out)
    plot_mem_bw_vs_freq(df, args.out)
    plot_bus_transactions(df, args.out)

if __name__ == "__main__":
    main()
