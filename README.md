

##  Overview  
**gem5 simulator** by running a **Matrix–Matrix multiplication (MM)** workload across different **CPU models**, **CPU frequencies**, and **memory configurations**.  


---

## 🔧 Setup & Build  

We followed the official gem5 build guide:  
👉 [gem5 Documentation – Building](https://www.gem5.org/documentation/general_docs/building)  

```bash
# Clone gem5
git clone https://gem5.googlesource.com/public/gem5
cd gem5

# Build ARM target (for aarch64 workloads)
scons build/ARM/gem5.opt -j$(nproc)

# Verify build
./build/ARM/gem5.opt --version

