#!/bin/sh
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
# Battery capacity and discharge power in influx line protocol (runs every 10 s
# inside metrics-manager). Prints nothing on hosts without a battery.
for bat in /sys/class/power_supply/BAT*; do
    [ -r "$bat/capacity" ] || continue
    cap=$(cat "$bat/capacity")
    status=$(cat "$bat/status" 2>/dev/null | tr -cd 'A-Za-z')
    power=""
    if [ -r "$bat/power_now" ]; then
        power=$(awk '{printf "%.2f", $1 / 1000000}' "$bat/power_now")
    elif [ -r "$bat/current_now" ] && [ -r "$bat/voltage_now" ]; then
        power=$(awk -v c="$(cat "$bat/current_now")" -v v="$(cat "$bat/voltage_now")" 'BEGIN {printf "%.2f", c * v / 1e12}')
    fi
    line="battery,battery=$(basename "$bat"),status=${status:-Unknown} capacity_pct=${cap}"
    [ -n "$power" ] && line="${line},power_w=${power}"
    echo "$line"
    break
done
