"""Tests of the code that will run on the board, using the emulator instead of the hardware.

  python -m pytest test_board_code.py -q

They use the emulator's manual clock, so they do not depend on the speed of the PC.
That the emulator itself behaves like the HLS code is checked separately in C simulation
(hls_check/compare_trace.py, results/sim_matcher_trace_417b049.txt).
"""
import base64
import io
import json
import os
import re

import numpy as np
import pytest

import board_check
import live_view as lv
import overlay_model
from flow_overlay import FlowOverlay
from flow_filters import DisplayFilter, moving, neighbour_ok, rim_ok, temporal_ok
from of_ref import encode_snapshot, flow_hls, pack_settings, to_gray
from sim_matcher import (COMPLETED_OFFSET, CONTROL_OFFSET, CONTROL_RESET, CONTROL_RUN, REQUEST_OFFSET,
                         SNAPSHOT_OFFSET, FrameSource, SimMatcher, SimOverlay)


@pytest.fixture(scope="module")
def scene():
    return FrameSource.synthetic(keep="jpeg")


def manual(scene, repeat=1):
    overlay = SimOverlay(scene, clock="manual", repeat=repeat)
    matcher = overlay.video.block_matching_0
    reader = lv.MotionReader(matcher, now=matcher.now, sleep=matcher.sleep)
    return overlay, matcher, reader


def test_first_result_needs_two_frames_and_names_them(scene):
    _, m, _ = manual(scene)
    m.write(CONTROL_OFFSET, CONTROL_RUN)
    m.write(REQUEST_OFFSET, 5)
    m.goto(2, 0)
    assert m.read(COMPLETED_OFFSET) == 0                    # frames 0 and 1 only fill the history
    m.goto(2, 500000)
    assert m.read(COMPLETED_OFFSET) == 0                    # still being written
    m.goto(3, 0)
    assert m.read(COMPLETED_OFFSET) == 5
    base = SNAPSHOT_OFFSET // 4
    assert (int(m.mmio.array[base]), int(m.mmio.array[base + 1])) == (0, 1)


def test_reader_returns_the_model_vectors(scene):
    _, m, reader = manual(scene)
    lv.start_matching(m)
    older, newer, dx, dy, trusted = reader.read()
    u, v, conf, _, _ = flow_hls(scene.small(older), scene.small(newer))
    assert newer == older + 1
    assert (dx == u).all() and (dy == v).all() and (trusted == conf).all()
    big, little = FrameSource.expected_motion(older)
    inside_big = np.zeros((22, 40), bool)
    (bx, by), _ = FrameSource._synthetic_positions(older)
    inside_big[by // 32 + 1:(by + 256) // 32 - 1, bx // 32 + 1:(bx + 256) // 32 - 1] = True
    assert (dx[inside_big] == big[0]).all() and (dy[inside_big] == big[1]).all()
    assert trusted[inside_big].mean() > 0.9                 # a few blocks have too little contrast


def test_settings_reach_the_matcher(scene):
    _, m, reader = manual(scene)
    lv.start_matching(m)
    lv.configure(m, min_contrast=8, min_gap=32, max_mean_sad=30, radius=1)
    older, newer, dx, dy, trusted = reader.read()
    u, v, conf, _, _ = flow_hls(scene.small(older), scene.small(newer), 8, 32, 30, 1)
    assert (dx == u).all() and (dy == v).all() and (trusted == conf).all()
    assert np.abs(dx).max() <= 1 and np.abs(dy).max() <= 1
    lv.use_defaults(m)
    older, newer, dx, dy, trusted = reader.read()
    u, v, conf, _, _ = flow_hls(scene.small(older), scene.small(newer))
    assert (dx == u).all() and (dy == v).all() and (trusted == conf).all()


def test_reset_empties_the_history(scene):
    _, m, reader = manual(scene)
    lv.start_matching(m)
    first = reader.read()
    m.write(CONTROL_OFFSET, CONTROL_RUN | CONTROL_RESET)
    m.advance(2.0)
    reset_frame = m.frame
    lv.start_matching(m)
    older, newer = reader.read()[:2]
    assert older > first[0] and older >= reset_frame        # only frames after the reset are compared


def test_reader_times_out_and_cancels(scene):
    _, m, _ = manual(scene)                                 # run bit never set: no result can come
    reader = lv.MotionReader(m, timeout=0.05, now=m.now, sleep=m.sleep)
    with pytest.raises(TimeoutError):
        reader.read()
    assert m.read(REQUEST_OFFSET) == 0


def test_filters():
    dx = np.zeros((22, 40), np.int8)
    dy = np.zeros((22, 40), np.int8)
    dx[5:10, 5:10] = 2                                      # a moving patch
    dx[15, 30] = 3                                          # a single vector on the rim
    dy[18, 3] = -2                                          # a single vector nobody agrees with
    assert not rim_ok(dx, dy)[15, 30] and rim_ok(dx, dy)[7, 7]
    assert rim_ok(dx, dy, radius=0).all()
    ok = neighbour_ok(dx, dy)
    assert ok[7, 7] and not ok[15, 30] and not ok[18, 3] and ok[0, 0]
    assert temporal_ok(dx, dy, dx.astype(np.int32), dy.astype(np.int32)).all()
    assert not temporal_ok(dx, dy, dx.astype(np.int32) + 2, dy.astype(np.int32)).any()
    trusted = np.ones((22, 40), bool)
    shown = DisplayFilter()(dx, dy, trusted)
    assert shown[7, 7] and not shown[15, 30] and not shown[18, 3]
    assert moving(dx, dy, shown).sum() == 25


@pytest.mark.parametrize("use_cv2", [True, False])
@pytest.mark.parametrize("channels", [3, 4])
def test_draw_motion_marks_only_shown_blocks(use_cv2, channels):
    if use_cv2 and lv.cv2 is None:
        pytest.skip("OpenCV not installed")
    dx = np.zeros((22, 40), np.int8)
    dy = np.zeros((22, 40), np.int8)
    shown = np.zeros((22, 40), bool)
    dx[4, 6], shown[4, 6] = 2, True                         # arrow to the right
    shown[10, 20] = True                                    # dot
    for size in ((720, 1280), (360, 640)):
        img = np.zeros(size + (channels,), np.uint8)
        lv.draw_motion(img, dx, dy, shown, use_cv2=use_cv2)
        s = size[0] / 720.0
        touched = np.nonzero(img[:, :, :3].any(axis=2))
        cy, cx = (4 + 0.5) * 32 * s, (6 + 0.5) * 32 * s
        arrow = (np.abs(touched[0] - cy) < 16 * s) & (touched[1] > cx - 8 * s) & (touched[1] < cx + 48 * s)
        dot = (np.abs(touched[0] - 10.5 * 32 * s) < 6 * s) & (np.abs(touched[1] - 20.5 * 32 * s) < 6 * s)
        assert arrow.any() and dot.any() and (arrow | dot).all()
        tip_x = touched[1][arrow].max()
        assert abs(tip_x - (cx + 4.0 * 4 * 2 * s)) <= 3     # length = gain 4 x 4 pixels x 2 units


def test_live_loop_with_pictures(scene):
    overlay, m, reader = manual(scene)
    lv.start_matching(m)
    shown = []

    class Keep:
        def show(self, rgb):
            shown.append(rgb.copy())

        def close(self):
            pass
    stats = lv.run_live(m, overlay.video.hdmi_in, seconds=600, max_updates=6, display=Keep(), width=640,
                        reader=reader, quiet=True)
    assert stats["updates"] == 6 and len(shown) == 6 and shown[0].shape == (360, 640, 3)
    assert stats["updates_with_motion"] == 1.0 and stats["extra_snapshots"] == 0
    yellow = (shown[-1][:, :, 0] > 200) & (shown[-1][:, :, 1] > 200) & (shown[-1][:, :, 2] < 80)
    assert yellow.sum() > 200                               # arrows were drawn
    assert m.read(REQUEST_OFFSET) == 0                      # the loop cancels its request


def test_background_frame_is_one_of_the_two_compared_frames(scene):
    overlay, m, reader = manual(scene)
    hdmi_in = overlay.video.hdmi_in
    lv.start_matching(m)
    for _ in range(5):
        older, newer = reader.read()[:2]
        hdmi_in.readframe()
        assert hdmi_in.last_index in (older, newer)
        m.advance(3.3)                                      # the rest of a slow loop


def test_live_loop_on_the_monitor(scene):
    overlay, m, reader = manual(scene)
    hdmi_in, hdmi_out = overlay.video.hdmi_in, overlay.video.hdmi_out
    hdmi_in.tie(hdmi_out)
    lv.start_matching(m)
    stats = lv.run_live(m, hdmi_in, hdmi_out, seconds=600, max_updates=4, display="hdmi", reader=reader, quiet=True)
    assert stats["updates"] == 4 and hdmi_out.frames_written == 4
    assert hdmi_out.last_frame.shape == (720, 1280, 4)
    assert hdmi_out.tied                                    # the direct connection is restored


def test_repeated_frames_of_a_30_fps_source(scene):
    _, m, reader = manual(scene, repeat=2)
    lv.start_matching(m)
    plain = lv.run_live(m, seconds=600, max_updates=20, display="none", retry_static=False, reader=reader, quiet=True)
    assert 0.4 <= plain["updates_with_motion"] <= 0.6       # every second pair of frames is identical
    retry = lv.run_live(m, seconds=600, max_updates=20, display="none", retry_static=True, reader=reader, quiet=True)
    assert retry["updates_with_motion"] == 1.0 and retry["extra_snapshots"] > 0


@pytest.mark.parametrize("loop_ms", [1.0, 4.0, 9.0, 21.0, 35.0])
def test_repeated_frames_whatever_the_loop_speed(scene, loop_ms):
    # after a snapshot of two identical frames, the next one must show the other kind of pair
    _, m, reader = manual(scene, repeat=2)
    lv.start_matching(m)
    for _ in range(12):
        older = reader.read()[0]
        m.sleep(loop_ms / 1000.0)                           # Python work between snapshot and next request
        if older % 2 == 0:                                  # frames 2n and 2n+1 show the same picture
            reader.wait_for_other_pairs(60.0)
            assert reader.read()[0] % 2 == 1
            m.sleep(loop_ms / 1000.0)


def test_long_pause_is_skipped_quickly(scene):
    _, m, reader = manual(scene)
    lv.start_matching(m)
    reader.read()
    before = m.maps_computed
    m.advance(100000.0)                                     # almost half an hour of video
    assert m.maps_computed == before                        # nothing is computed while nobody asks
    older, newer = reader.read()[:2]
    assert older >= 100000 and newer == older + 1


def test_notebook_display_runs(capsys):
    pytest.importorskip("IPython")
    screen = lv.NotebookDisplay()
    screen.show(np.zeros((90, 160, 3), np.uint8))
    screen.show(np.full((90, 160, 3), 200, np.uint8))
    screen.close()


def test_c_version_equals_the_model():
    import os
    import c_flow
    if not os.path.exists(c_flow.library_path()) and c_flow.find_compiler() is None:
        pytest.skip("no C compiler (set the environment variable CC)")
    assert c_flow.self_check(c_flow.CFlow(), pairs=12) == 12 * 6 * 880


def test_bench_draw_stage_counts_marks_and_keeps_the_frames():
    import bench
    frames = bench.synthetic_frames(3)
    before = [f.copy() for f in frames]
    settings = (16, 64, 24, 3)
    drawer = bench.Drawer(settings[3])
    total, stages, words = bench.run_hls_numpy(frames, settings, drawer)
    plain_total, plain_stages, plain_words = bench.run_hls_numpy(frames, settings)
    assert (words == plain_words).all()                     # drawing does not change the result
    assert all((a == b).all() for a, b in zip(frames, before))      # it draws on copies
    assert drawer.updates == 2 and drawer.arrows > 2 * 400  # the tiles move 1 unit: most blocks get an arrow
    assert stages["draw"] > 0 and plain_stages["draw"] == 0
    assert total >= stages["draw"]


def hardware_arrows(scene):
    overlay, m, reader = manual(scene)
    ip = overlay.video.flow_overlay_0
    return overlay, m, reader, ip, FlowOverlay(ip, now=m.now, sleep=m.sleep)


def random_vectors(seed):
    rng = np.random.RandomState(seed)
    return rng.randint(-3, 4, (22, 40)), rng.randint(-3, 4, (22, 40)), rng.rand(22, 40) < 0.5


def test_hardware_arrows_change_only_at_a_frame_start(scene):
    _, m, _, ip, arrows = hardware_arrows(scene)
    m.goto(5, 1000)
    for n in range(4):                                      # uses both maps twice
        dx, dy, shown = random_vectors(n)
        arrows.show_motion(dx, dy, shown)
        frame = m.frame
        if n == 0:
            assert frame == 5                               # the first map needs no waiting
            assert (ip.monitor() == scene.rgb(4)).all()     # and is not visible yet
        else:
            assert frame == 5 + n                           # waited until the previous map was in use
            words = encode_snapshot(*last)[2:]
            assert (ip.monitor() == overlay_model.draw(scene.rgb(frame - 1), words)).all()
        last = (dx, dy, shown & ((dx != 0) | (dy != 0)))    # still blocks get no dot by default
    m.goto(m.frame + 1, 0)
    m.advance(0.5)
    arrows.hide()
    assert not (ip.monitor() == scene.rgb(m.frame - 1)).all()
    m.goto(m.frame + 1, 1)
    assert (ip.monitor() == scene.rgb(m.frame - 1)).all()


def test_live_loop_with_hardware_arrows(scene):
    overlay, m, reader, ip, arrows = hardware_arrows(scene)
    hdmi_in, hdmi_out = overlay.video.hdmi_in, overlay.video.hdmi_out
    hdmi_in.tie(hdmi_out)
    hdmi_in.readframe = hdmi_out.writeframe = None          # Python must not touch the video
    lv.start_matching(m)
    pictures = []
    show = arrows.show_motion

    def show_and_look(dx, dy, shown):
        show(dx, dy, shown)
        arrows.wait_until_used()
        pictures.append((m.frame, ip.monitor(), (dx, dy, moving(dx, dy, shown))))

    arrows.show_motion = show_and_look
    every_second = np.arange(880).reshape(22, 40) % 2 == 0
    stats = lv.run_live(m, hdmi_in, hdmi_out, display=arrows, reader=reader, max_updates=4, quiet=True,
                        display_filter=lambda dx, dy, trusted: trusted & every_second)
    assert stats["updates"] == 4 and hdmi_out.tied
    for frame, picture, vectors in pictures:
        assert vectors[2].any() and not (vectors[2] & ~every_second).any()      # the filter is applied
        assert (picture == overlay_model.draw(scene.rgb(frame - 1), encode_snapshot(*vectors)[2:])).all()
    m.advance(1)
    assert not arrows.status()[0]                           # switched off at the end


def test_hardware_arrows_without_video_give_a_clear_error(scene):
    _, m, _, ip, arrows = hardware_arrows(scene)
    ip.video_on = False
    arrows.self_check()
    arrows.test_pattern()
    with pytest.raises(TimeoutError, match="hdmi_out"):
        arrows.show_motion(*random_vectors(0))


def test_arrow_table_of_the_hardware_matches_the_model():
    import os
    import sys
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "flow_overlay")
    if not os.path.isdir(folder):
        pytest.skip("the hardware folder is not here")
    overlay_model.selftest()
    sys.path.insert(0, folder)
    from make_arrow_shapes import header
    with open(os.path.join(folder, "arrow_shapes.h")) as f:
        assert f.read() == header()


def test_pack_settings_is_the_register_layout():
    assert pack_settings() == 16 | (64 << 8) | (24 << 22) | (3 << 30)


# ---- board_check.py: it must notice what is wrong, and only that --------------------------
@pytest.fixture(scope="module")
def exact_scene():
    return FrameSource.synthetic(keep="raw")                # the check compares pictures, so no JPEG


def checked(scene, folder, change=lambda video: None, ask=lambda question: "y"):
    """Runs the whole check on the emulator after change(overlay.video). Returns it and its file."""
    overlay, matcher, _ = manual(scene)
    change(overlay.video)
    path = os.path.join(str(folder), "result.html")
    result = board_check.run(overlay=overlay, seconds=0.5, ask=ask, out=path,
                             now=matcher.now, sleep=matcher.sleep)
    assert matcher.read(CONTROL_OFFSET) == 0                # matching is off at the end, whatever happened
    with open(path, encoding="utf-8") as f:
        return result, f.read()


def test_board_check_without_faults(exact_scene, tmp_path):
    result, page = checked(exact_scene, tmp_path)
    assert result.titles(False) == "none" and result.titles(None) == "Chip file"        # there is no chip here
    numbers = result.numbers["chip against model, per compared result"]
    assert numbers["blocks different"] == [0, 0, 0] and min(numbers["blocks moving"]) > 20
    assert "NOT a board" in page and "data:image/jpeg" in page and "pointing the way they moved" in page


def test_board_check_notices_faults(exact_scene, tmp_path):
    def one_wrong_block_and_no_arrow_block(video):
        right = video.block_matching_0._words

        def wrong(*args):
            words = right(*args).copy()
            words[345] ^= 1
            return words
        video.block_matching_0._words = wrong
        del video.flow_overlay_0
    result, page = checked(exact_scene, tmp_path, one_wrong_block_and_no_arrow_block)
    assert result.titles(False) == "Chip against Python model"
    assert result.titles(None) == "Chip file, Arrow block, Test picture, Live arrows"
    data = np.load(io.BytesIO(base64.b64decode(re.search("octet-stream;base64,([^']+)", page).group(1))))
    pair = result.numbers["chip against model, per compared result"]["pair of the five pictures"][-1]
    old, new = [to_gray(np.ascontiguousarray(p[:, :, :3])) for p in data["pictures"][pair:pair + 2]]
    u, v, _, _, _ = flow_hls(old, new)                      # the file is enough to find the wrong block again
    assert np.argwhere((u != data["dx"]) | (v != data["dy"])).tolist() == [[345 // 40, 345 % 40]]

    def stuck_memory_bit(video):
        arrows, sync = video.flow_overlay_0, video.flow_overlay_0._sync

        def stuck():
            sync()
            arrows._mem[[0x2000 // 4 + 100, 0x3000 // 4 + 100]] |= 1
        arrows._sync = stuck
    assert checked(exact_scene, tmp_path, stuck_memory_bit)[0].titles(False) == "Arrow block"

    def full_hd_source(video):
        video.hdmi_in.mode.width, video.hdmi_in.mode.height = 1920, 1080
    result, page = checked(exact_scene, tmp_path, full_hd_source)
    assert result.titles(False) == "Video" and "set it to 1280 x 720" in page


def test_board_check_does_not_judge_when_pictures_are_missed(exact_scene, tmp_path):
    def slow_python(video):
        readframe = video.hdmi_in.readframe

        def late():
            video.block_matching_0.advance(1.5)
            return readframe()
        video.hdmi_in.readframe = late
    result, page = checked(exact_scene, tmp_path, slow_python, ask=lambda question: "it flickers")
    assert result.titles(False) == "none" and "it flickers" in page
    assert result.titles(None) == "Chip file, Video, Chip against Python model, Test picture, Live arrows"


def test_board_check_goes_on_when_it_cannot_ask(exact_scene, tmp_path):
    def no_keyboard(question):
        raise EOFError
    result, _ = checked(exact_scene, tmp_path, ask=no_keyboard)
    assert result.titles(False) == "none"
    assert result.titles(True) == "Motion search, Chip against Python model, Arrow block, Software speed"


def test_the_chip_files_are_where_the_notebooks_look_for_them():
    assert lv.find_bitstream() == lv.find_bitstream("arrows_trial.bit")
    assert os.path.exists(lv.find_bitstream("block_matching.bit"))
    with pytest.raises(IOError):
        lv.find_bitstream("other.bit")
    for name in ("Board_Check.ipynb", "Live_Demo.ipynb"):
        with open(os.path.join(os.path.dirname(os.path.abspath(lv.__file__)), name), encoding="utf-8") as f:
            for cell in json.load(f)["cells"]:
                if cell["cell_type"] == "code":
                    assert not cell["outputs"]
                    compile("".join(cell["source"]), name, "exec")
