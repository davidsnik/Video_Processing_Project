# Motion arrows on live video: short handover

29 Dec 2026, branch `software_reference`

Our board takes live video, works out which way each part of the picture moves, and draws yellow arrows on it. New since 29 Dec: the chip draws the arrows itself, so the video can stay at 60 pictures per second.

**Checked in simulation only. It has not run on a board yet.**

![Street clip: a red car drives to the left, with yellow arrows on it](software_reference/results/hardware_arrows_street.gif)

*Part of a real clip (Pexels, free licence), slowed down. The arrows are drawn by the PC model of the hardware; it is not a recording of a monitor. The car's arrows show its movement. Most small arrows on the building come from the slowly turning camera.*

## How it works

HDMI in → **find the movement** (chip) → **hide unreliable arrows** (Python on the board) → **draw the arrows** (chip, new) → monitor

The picture is cut into 880 squares of 32 × 32 pixels. For each square the chip looks where its pattern went between two pictures, up to 12 pixels in each direction. There is no neural network in it. The video itself runs straight through the chip; Python only handles the 880 results.

## What belongs to what

| Part | Where | Runs on |
|---|---|---|
| Finds the movement (made by a teammate) | `block_matching/`. The newest version is on the branch `optical_flow_block_matching_algo`; this branch holds the one of 13 Dec | Chip |
| **Draws the arrows (new)** | [`flow_overlay/`](flow_overlay/README.md) | Chip |
| **Sends the arrows to the chip (new)** | [`software_reference/flow_overlay.py`](software_reference/flow_overlay.py) | Board |
| Hides unreliable arrows | [`software_reference/flow_filters.py`](software_reference/flow_filters.py) | Board |
| Runs everything: start here | [`software_reference/Live_Demo.ipynb`](software_reference/Live_Demo.ipynb), [`live_view.py`](software_reference/live_view.py) | Board or PC |
| Stands in for the board | [`software_reference/sim_matcher.py`](software_reference/sim_matcher.py) | PC |

Everything else is explained in [`software_reference/README.md`](software_reference/README.md).

## What changed

| Version | Change |
|---|---|
| **29 Dec** | **The chip draws the arrows.** Before, Python had to copy and repaint every picture it showed |
| 24 Dec | Arrows on moving video, drawn by Python. Filter for unreliable arrows. A stand-in for the board, to test on a PC |
| 23 Dec | The Python model follows the new settings of the hardware |
| 15 Dec | The hardware's calculation written in Python, to check the hardware |

## Result

| | |
|---|---|
| Pixels drawn wrongly by the new circuit | 0 of 1,233,920 (simulation) |
| Extra delay of the video | 49 ns |
| Whole design with both circuits | fast enough for 60 pictures per second; uses 32% of the logic and 44% of the block RAM (trial with Vivado 2023.1) |
| Arrow updates per second on a laptop with the emulated board | 20 when Python draws, 53 when the chip draws |
| Arrows that a second method agrees with, on the clip above | 49% without the filter, 91% with it |

## Try it on a PC

```
git clone -b software_reference https://github.com/davidsnik/Video_Processing_Project.git
cd Video_Processing_Project/4-video_processing_project/software_reference
pip install -r requirements.txt
python live_view.py --display overlay
```

A window shows the emulated monitor for 15 seconds, with a built-in test scene.

## Still to do

1. Try it on a board. A ready-made chip file with both circuits is in [`flow_overlay/trial_bitstream/`](flow_overlay/trial_bitstream); it has never been loaded on a board. [These three steps](flow_overlay/README.md#try-it-on-a-board) show how. It starts with [this test picture](software_reference/results/hardware_arrows_test_picture.png): every arrow must point away from the blue dot.
2. Note the updates per second that the notebook prints. The board's processor has not been measured.
3. Decide with the team whether the new circuit goes into the final build. It takes two changes, listed in [`flow_overlay/README.md`](flow_overlay/README.md#build-and-check). The shared `block_matching.bit` does not contain it yet.
