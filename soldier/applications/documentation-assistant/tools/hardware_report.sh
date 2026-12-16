#!/bin/bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Intel Hardware and Software Setup Report
# Focus: Performance-related configurable settings

echo "==============================================="
echo "INTEL HARDWARE AND SOFTWARE SETUP REPORT"
echo "Generated: $(date)"
echo "==============================================="

# CPU MODEL AND MAKE
echo -e "\n=== CPU MODEL AND MAKE ==="
lscpu | grep -E "Model name:|Vendor ID:|CPU family:|Model:|Stepping:|CPU max MHz:|CPU min MHz:"

# CPU TOPOLOGY
echo -e "\n=== CPU TOPOLOGY ==="
echo "Physical Cores: $(grep "cpu cores" /proc/cpuinfo | head -1 | awk '{print $4}')"
threads=$(grep "siblings" /proc/cpuinfo | head -1 | awk '{print $3}')
cores=$(grep "cpu cores" /proc/cpuinfo | head -1 | awk '{print $4}')
echo "Threads per Core: $((threads / cores))"
echo "Total Threads: $(grep -c ^processor /proc/cpuinfo)"

# HYPERTHREADING
echo -e "\n=== HYPERTHREADING ==="
if [ "$threads" -gt "$cores" ]; then
    echo "Hyperthreading: ENABLED"
else
    echo "Hyperthreading: DISABLED"
fi

# VIRTUALIZATION
echo -e "\n=== VIRTUALIZATION ==="
if grep -q "vmx" /proc/cpuinfo; then
    echo "Intel VT-x: ENABLED"
else
    echo "Intel VT-x: DISABLED"
fi
if [ -d /sys/firmware/efi ]; then
    echo "IOMMU (VT-d): $(dmesg 2>/dev/null | grep -q "DMAR" && echo 'ENABLED' || echo 'NOT DETECTED')"
fi

# TURBO BOOST
echo -e "\n=== TURBO BOOST ==="
turbo_status=$(cat /sys/devices/system/cpu/intel_pstate/no_turbo)
if [ "$turbo_status" = "0" ]; then
    echo "Intel Turbo Boost: ENABLED"
else
    echo "Intel Turbo Boost: DISABLED"
fi

# INTEL PSTATE DRIVER
echo -e "\n=== INTEL PSTATE DRIVER ==="
echo "Status: $(cat /sys/devices/system/cpu/intel_pstate/status 2>/dev/null)"
echo "Min P-state: $(cat /sys/devices/system/cpu/intel_pstate/min_perf_pct)%"
echo "Max P-state: $(cat /sys/devices/system/cpu/intel_pstate/max_perf_pct)%"

# HWP (HARDWARE P-STATES)
echo -e "\n=== HWP (HARDWARE P-STATES) ==="
if grep -q 'hwp' /proc/cpuinfo; then
    echo "HWP: ENABLED"
    if [ -f /sys/devices/system/cpu/intel_pstate/hwp_dynamic_boost ]; then
        hwp_dyn=$(cat /sys/devices/system/cpu/intel_pstate/hwp_dynamic_boost)
        echo "HWP Dynamic Boost: $([ "$hwp_dyn" = "1" ] && echo 'ENABLED' || echo 'DISABLED')"
    fi
else
    echo "HWP: DISABLED"
fi

# CPU GOVERNOR AND FREQUENCY SCALING (PER CORE)
echo -e "\n=== CPU GOVERNOR AND FREQUENCY (PER CORE) ==="
driver=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_driver 2>/dev/null)
echo "Scaling Driver: $driver"
echo "Available Governors: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors 2>/dev/null)"
echo ""

num_cpus=$(grep -c ^processor /proc/cpuinfo)
printf "%-6s %-14s %-10s %-10s %-12s %-12s\n" "CPU" "Governor" "Min(MHz)" "Max(MHz)" "HW_Min(MHz)" "HW_Max(MHz)"
printf "%-6s %-14s %-10s %-10s %-12s %-12s\n" "---" "---------" "--------" "--------" "----------" "----------"
for ((i=0; i<num_cpus; i++)); do
    base="/sys/devices/system/cpu/cpu$i/cpufreq"
    governor=$(cat "$base/scaling_governor" 2>/dev/null)
    scaling_min=$(cat "$base/scaling_min_freq" 2>/dev/null)
    scaling_max=$(cat "$base/scaling_max_freq" 2>/dev/null)
    hw_min=$(cat "$base/cpuinfo_min_freq" 2>/dev/null)
    hw_max=$(cat "$base/cpuinfo_max_freq" 2>/dev/null)

    if [ ! -z "$governor" ]; then
        printf "%-6s %-14s %-10s %-10s %-12s %-12s\n" \
            "CPU$i" "$governor" \
            "$((scaling_min / 1000))" "$((scaling_max / 1000))" \
            "$((hw_min / 1000))" "$((hw_max / 1000))"
    fi
done

# C-STATES
echo -e "\n=== C-STATES ==="
echo "Max C-state (intel_idle): C$(cat /sys/module/intel_idle/parameters/max_cstate)"
echo ""
printf "%-12s %-10s %-12s\n" "State" "Status" "Latency(us)"
printf "%-12s %-10s %-12s\n" "-----" "------" "-----------"
ls -d /sys/devices/system/cpu/cpu0/cpuidle/state* 2>/dev/null | sort | while read state; do
    name=$(cat "$state/name" 2>/dev/null)
    latency=$(cat "$state/latency" 2>/dev/null)
    disabled=$(cat "$state/disable" 2>/dev/null)
    status=$([ "$disabled" = "1" ] && echo "DISABLED" || echo "ENABLED")
    printf "%-12s %-10s %-12s\n" "$name" "$status" "$latency"
done

# POWER SETTINGS SUMMARY TABLE (per-core P-state + C-state + Uncore)
echo -e "\n=== POWER SETTINGS SUMMARY TABLE ==="
(
    set +e

    _num_cpus=$(grep -c ^processor /proc/cpuinfo)

    # Discover C-state names dynamically from cpu0
    _cstate_names=()
    while IFS= read -r _sdir; do
        _name=$(cat "$_sdir/name" 2>/dev/null)
        [ -n "$_name" ] && _cstate_names+=("$_name")
    done < <(ls -d /sys/devices/system/cpu/cpu0/cpuidle/state* 2>/dev/null | sort)

    if [ "${#_cstate_names[@]}" -eq 0 ]; then
        echo "C-state information not available, skipping table"
        exit 0
    fi

    # Uncore frequency from sysfs (package-level, use first domain found)
    _unc_max="N/A"
    _unc_min="N/A"
    _unc_now="N/A"
    for _udir in /sys/devices/system/cpu/intel_uncore_frequency/*/; do
        if [ -d "$_udir" ]; then
            _raw_max=$(cat "${_udir}max_freq_khz" 2>/dev/null)
            _raw_min=$(cat "${_udir}min_freq_khz" 2>/dev/null)
            [ -n "$_raw_max" ] && _unc_max="$((_raw_max / 1000))"
            [ -n "$_raw_min" ] && _unc_min="$((_raw_min / 1000))"
            break
        fi
    done

    # Try turbostat for current uncore frequency (optional)
    if command -v turbostat &>/dev/null; then
        _unc_cur=$(sudo turbostat -q -n 1 -s UncMHz 2>/dev/null | awk 'NR==2 && $1+0>0 {print int($1+0.5)}')
        [ -n "$_unc_cur" ] && _unc_now="$_unc_cur"
    fi

    # Column widths: Core(4) Max(6) Min(6) Now(6) Governor(11) | each Cstate(7) | UncMax(7) UncMin(8) UncNow(7)
    _p_w=$((4 + 1 + 6 + 1 + 6 + 1 + 6 + 1 + 11))   # 37
    _cs_w=$(( ${#_cstate_names[@]} * 8 ))
    _uc_w=24

    echo ""
    printf "Power settings:\n\n"
    printf "%-${_p_w}s " "P-STATE INFO"
    printf "%-${_cs_w}s " "C-STATES DISABLED?"
    printf "%s\n" "UNCORE INFO"

    # Column headers
    printf "%4s %6s %6s %6s %11s" "Core" "Max" "Min" "Now" "Governor"
    for _n in "${_cstate_names[@]}"; do printf " %7s" "$_n"; done
    printf " %7s %8s %7s\n" "Max" "Min" "Now"

    # Separator
    printf "%4s %6s %6s %6s %11s" "====" "======" "======" "======" "==========="
    for _n in "${_cstate_names[@]}"; do printf " %7s" "======="; done
    printf " %7s %8s %7s\n" "=======" "========" "======="

    # Per-CPU rows
    for ((_i=0; _i<_num_cpus; _i++)); do
        _base="/sys/devices/system/cpu/cpu${_i}/cpufreq"
        _gov=$(cat "$_base/scaling_governor" 2>/dev/null || echo "N/A")
        _max_k=$(cat "$_base/cpuinfo_max_freq" 2>/dev/null)
        _min_k=$(cat "$_base/scaling_min_freq" 2>/dev/null)
        _cur_k=$(cat "$_base/scaling_cur_freq" 2>/dev/null)
        [ -n "$_max_k" ] && _max_m="$((_max_k / 1000))" || _max_m="N/A"
        [ -n "$_min_k" ] && _min_m="$((_min_k / 1000))" || _min_m="N/A"
        [ -n "$_cur_k" ] && _now_m="$((_cur_k / 1000))" || _now_m="N/A"

        printf "%4d %6s %6s %6s %11s" "$_i" "$_max_m" "$_min_m" "$_now_m" "$_gov"

        while IFS= read -r _sdir; do
            _dis=$(cat "$_sdir/disable" 2>/dev/null)
            [ "$_dis" = "1" ] && printf " %7s" "YES" || printf " %7s" "no"
        done < <(ls -d "/sys/devices/system/cpu/cpu${_i}/cpuidle/state"* 2>/dev/null | sort)

        printf " %7s %8s %7s\n" "$_unc_max" "$_unc_min" "$_unc_now"
    done
) 2>/dev/null || echo "Power settings table generation failed, skipping..."

# ENERGY PERFORMANCE PREFERENCE (PER CORE)
echo -e "\n=== ENERGY PERFORMANCE PREFERENCE (PER CORE) ==="
if [ -f /sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference ]; then
    echo "Available Preferences: $(cat /sys/devices/system/cpu/cpu0/cpufreq/energy_performance_available_preferences 2>/dev/null)"
    echo ""
    for ((i=0; i<num_cpus; i++)); do
        epp=$(cat /sys/devices/system/cpu/cpu$i/cpufreq/energy_performance_preference 2>/dev/null)
        echo "CPU$i EPP: $epp"
    done
else
    echo "Energy Performance Preference: NOT AVAILABLE"
fi

# NUMA TOPOLOGY
echo -e "\n=== NUMA TOPOLOGY ==="
if command -v numactl &> /dev/null; then
    numactl --hardware
else
    lscpu | grep -E "NUMA"
fi

# KERNEL CPU ISOLATION / PINNING
echo -e "\n=== KERNEL CPU SETTINGS ==="
echo "Kernel Command Line: $(cat /proc/cmdline)"
echo ""
if [ -f /sys/devices/system/cpu/isolated ]; then
    isolated=$(cat /sys/devices/system/cpu/isolated)
    echo "Isolated CPUs: $([ -z "$isolated" ] && echo 'NONE' || echo "$isolated")"
fi
if [ -f /sys/devices/system/cpu/nohz_full ]; then
    nohz=$(cat /sys/devices/system/cpu/nohz_full)
    echo "NOHZ Full CPUs: $([ -z "$nohz" ] && echo 'NONE' || echo "$nohz")"
fi

# IRQ BALANCE
echo -e "\n=== IRQ BALANCE ==="
if systemctl is-active --quiet irqbalance 2>/dev/null; then
    echo "irqbalance: RUNNING"
else
    echo "irqbalance: NOT RUNNING"
fi

# TRANSPARENT HUGE PAGES
echo -e "\n=== TRANSPARENT HUGE PAGES ==="
if [ -f /sys/kernel/mm/transparent_hugepage/enabled ]; then
    echo "THP: $(cat /sys/kernel/mm/transparent_hugepage/enabled)"
fi
if [ -f /sys/kernel/mm/transparent_hugepage/defrag ]; then
    echo "THP Defrag: $(cat /sys/kernel/mm/transparent_hugepage/defrag)"
fi

# SWAP
echo -e "\n=== SWAP ==="
echo "Swappiness: $(cat /proc/sys/vm/swappiness)"
swapon --show

# REAL-TIME STATISTICS (from turbostat)
echo -e "\n=== REAL-TIME STATISTICS (turbostat, 1 sample) ==="
if command -v turbostat &> /dev/null; then
    sudo turbostat -n 1 2>/dev/null | head -25
else
    echo "turbostat not installed"
fi

# MEMORY INFO
echo -e "\n=== MEMORY INFO ==="
free -h
echo ""
grep -E "MemTotal:|MemAvailable:|HugePages_Total:|HugePages_Free:|Hugepagesize:" /proc/meminfo

echo -e "\n==============================================="
echo "END OF REPORT"
echo "==============================================="
