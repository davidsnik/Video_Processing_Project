# Trial chip file with both circuits

Made on 29 Dec 2026 with Vivado 2023.1 from the course's base design, `block_matching` (commit 417b049) and `flow_overlay`. **Never loaded on a board.** It is meant for a first try and is not the team's file: that is `block_matching/build/block_matching.bit`, made with Vivado 2026.1 and without the arrows.

| File | Content |
|---|---|
| `arrows_trial.bit`, `arrows_trial.hwh` | For the board. PYNQ needs both, with the same name |
| `reports/timing_summary.rpt` | All timing constraints met. Worst setup slack +0.220 ns, worst hold slack +0.006 ns, no failing endpoint |
| `reports/timing_worst_setup.rpt`, `reports/timing_worst_hold.rpt` | The tightest paths |
| `reports/utilization.rpt`, `reports/utilization_by_block.rpt` | 17,125 LUT (32%), 27,988 flip-flops (26%), 62 block RAMs (44%), 39 DSP (18%) |

The reports are Vivado's own text. Removed: the computer name, folder paths and, in the timing summary, the path details after the tables. Two folder paths were also removed from the `.hwh`.

How to use it: [three steps](../../README.md#try-it-on-a-board).
