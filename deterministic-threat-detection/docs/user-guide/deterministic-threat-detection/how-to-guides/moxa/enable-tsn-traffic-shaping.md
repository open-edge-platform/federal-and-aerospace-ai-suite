<!--hide_directive
```{eval-rst}
.. meta::
   :description: Enable the IEEE 802.1Qbv Time-Aware Shaper on the Moxa switch so that critical traffic gets protected time slots.
   :keywords: TSN, IEEE 802.1Qbv, Time-Aware Shaper, Qbv, Moxa, Schedule Gate, PCP, VLAN
```
hide_directive-->

# Enable Time-Sensitive Networking (TSN) Traffic Shaping (IEEE 802.1Qbv)

This guide explains how to enable the IEEE 802.1Qbv Time-Aware Shaper on the
Moxa switch. The shaper opens and closes the egress queues of a port on a
repeating schedule, which gives critical traffic protected time slots and keeps
background load from delaying it.

## Shaper Schedule

Port 1 (towards machine-1, where all camera data and the load arrive) runs a 100 ms cycle:

| Slot | Length | Open queues | Traffic                                               |
| ---- | ------ | ----------- | ----------------------------------------------------- |
| 0    | 90 ms  | 6, 1, 0     | Cameras (VLAN 1 = queue 1; Basler frames use queue 0) |
| 1    | 10 ms  | 5, 1, 0     | Background load (VLAN 5 = queue 5) and cameras        |

The Priority Code Point (PCP) of a frame selects the queue, so the load (PCP 5) can only
leave in the 10 ms slot, about 10% of the link. Without the shaper, the load (PCP 5)
outranks the cameras (PCP 1) and starves them.

```mermaid
flowchart LR
    subgraph Cycle["100 ms cycle on port 1"]
        S0["0-90 ms<br/>queues 6,1,0<br/>cameras"] --> S1["90-100 ms<br/>queues 5,1,0<br/>load + cameras"] --> S0
    end
```

## Steps

1. **Turn the shaper on for the port.** In the web interface, go to
   **Layer 2 Switching > Time-aware Shaper**, edit the port, and enable **Schedule Gate**.
   The command line cannot do this. Without it, the schedule is stored but never runs.

   ![Moxa Time-Aware Shaper](../../_assets/moxa-time-aware-shaper.png)

2. **Set the schedule.** Either use the web interface:

   ![Moxa Time-Aware Shaper port settings](../../_assets/moxa-time-aware-shaper-port-setting.png)

   or the script (run from machine-2 after `make -C src/dashboard deploy-switch`; see [Configure the Moxa TSN Switch](./configure-moxa-switch.md#scripts)):

   ```bash
   python3 -I ~/moxa/tas_config.py set --port 1 --slot 90000:6,1,0 --slot 10000:5,1,0
   python3 -I ~/moxa/tas_config.py get --port 1
   python3 -I ~/moxa/tas_config.py clear --port 1
   ```

   The dashboard toggle runs `set` and `clear` for you with these slots. `SWITCH_SCHEDULE` in
   `src/dashboard/.env` changes the slots. Enabling takes about 10 s. Disabling takes up to
   30 s.

3. **Verify.** `get` must report `operative: active`. If it reports `not active`, step 1 was skipped.

> [!IMPORTANT]
> Slot lengths and queues depend on your streams, packet sizes, and latency needs. The values
> above are those of the demonstration. Keep the queues used by Precision Time Protocol (PTP) and
> management open at all times, and never shape the port that carries your own management session
> (the scripts refuse port 2).

## Further Reading

[Moxa TSN-G5000 Series User Manual](https://www.moxa.com/getmedia/a0db0ef9-2741-4bad-91c6-1ec1827aca64/moxa-tsn-g5000-series-web-console-manual-v2.3.pdf)
