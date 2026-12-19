from workflows.runway_timing import _portrait_cuts


def test_portrait_recovers_tinted_outfit_only_at_confirmed_cut():
    # A short colour dropout at the end of white, then a blue outfit
    # incorrectly detected as green against a green-tinted set.
    cues = [(3, 0, 27), (7, 27, 60), (6, 60, 61), (8, 61, 120)]
    frames = [bytes([value]) * 24 for value in (170, 90, 145, 35) for _ in range(30)]
    scores = [[0.0] * 9 for _ in frames]
    for frame in range(30, 60):
        scores[frame][7] = 1.0
    for frame in range(90, 120):
        scores[frame][8] = 1.0
    # Keep scene lengths within the alignment window as in the 26s take.
    frames += [frames[-1]] * 240
    scores += [scores[-1]] * 240
    cues[-1] = (8, 61, len(frames))
    expected = [(3, 0, 30), (7, 30, 60), (6, 60, 90), (8, 90, len(frames))]
    assert _portrait_cuts(cues, frames, scores) == expected
    assert _portrait_cuts(cues, [frames[0]] * len(frames), scores) == cues
    scores[91][8] = 0.0
    assert _portrait_cuts(cues, frames, scores)[2:] == cues[2:]
