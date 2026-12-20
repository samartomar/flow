# Windows download licenses

Flow's own code is available under the MIT license in LICENSE. The Windows
download includes the following speech and media software.

| Component | License information |
| --- | --- |
| ONNX ASR and ONNX Runtime | See the included MIT licenses and runtime notices. |
| Piper and its eSpeak NG speech components | Piper is GPL-3.0-or-later. Its wheel includes eSpeak NG data and bridge, Apache-licensed g2pW code and MIT-licensed Hebrew processing code. |
| edge-tts | LGPLv3, with an MIT-licensed subtitle module. |
| PyAV and FFmpeg | PyAV is BSD-3-Clause. Its Windows wheel supplies FFmpeg shared libraries and external codec libraries, including GPL-licensed x264 and x265. |
| sounddevice and PortAudio (`_sounddevice_data`) | MIT License (PortAudio binaries by Ross Bencina and Phil Burk; Steinberg ASIO SDK notice included in `_sounddevice_data/portaudio-binaries/README.md`). |
| NumPy | BSD-3-Clause License, with bundled third-party notices under `licenses/numpy`. |
| IBM Plex fonts | SIL Open Font License. The text accompanies the fonts under _internal/flow/assets/fonts. |

The licenses folder contains notices copied from the installed distributions.
Download flow-windows-x64-sources.zip beside the executable zip on the same
GitHub release. See THIRD-PARTY-SOURCES.md for its contents and build information.
Voice and recognition model weights downloaded separately have their own licenses.
