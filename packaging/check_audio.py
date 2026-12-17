"""Exercise optional audio engines offline, without a microphone or an account."""
import io

import av
import numpy as np

from flow import edge, live


def check_edge():
    """Encode a test tone and follow the MP3 to mono PCM path used by Edge."""
    assert edge.available()
    rate = 24000
    samples = (8192 * np.sin(np.arange(rate // 4) * 440 * 2 * np.pi / rate)).astype("int16")
    frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
    frame.sample_rate = rate
    data = io.BytesIO()
    with av.open(data, "w", format="mp3") as output:
        stream = output.add_stream("mp3", rate=rate)
        stream.layout = "mono"
        for packet in stream.encode(frame) + stream.encode(None):
            output.mux(packet)
    data.seek(0)
    resampler = av.AudioResampler(format="s16", layout="mono", rate=edge.SAMPLE_RATE)
    with av.open(data, "r", format="mp3") as source:
        pcm = b"".join(edge.pcm(out) for decoded in source.decode(audio=0)
                       for out in resampler.resample(decoded))
    assert np.max(np.abs(np.frombuffer(pcm, dtype=np.int16))) > 1000
    print("Edge MP3 decoded to PCM", len(pcm), "bytes", av.__version__)


def check_live():
    rtc = live.Rtc(lambda message: None, lambda audio: None)
    try:
        wire = live.to_wire(np.full(320, .25, dtype=np.float32))
        rtc.send(wire)
        track = rtc._pc.getSenders()[0].track
        frame = rtc._wait(track.recv())
        assert frame.sample_rate == 48000
        np.testing.assert_array_equal(frame.to_ndarray()[0], wire)
        print("Live microphone track", frame.samples, "samples")
    finally:
        rtc.close()


if __name__ == "__main__":
    check_edge()
    check_live()
