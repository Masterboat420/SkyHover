# Third-party notices

SkyHover's own code is under the MIT License. It uses the work below, which keeps its own licence. The full licence texts come with each package and at the links.

## Software

| Project | Licence |
|---|---|
| [Freefall](https://github.com/walidboulanouar/freefall), Copyright (c) 2026 Freefall contributors | MIT |
| [Qt for Python (PySide6, Shiboken6)](https://doc.qt.io/qtforpython-6/) | LGPL-3.0 (also available under GPL) |
| [Supertonic Python package](https://github.com/supertone-inc/supertonic), Copyright (c) 2025 Supertone Inc. The text preparation in `natural_voice.py` follows it. | MIT |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime), [onnx-asr](https://github.com/istupakov/onnx-asr), [python-sounddevice](https://github.com/spatialaudio/python-sounddevice), [mss](https://github.com/BoboTiG/python-mss), [comtypes](https://github.com/enthought/comtypes), [PyWinRT](https://github.com/pywinrt/pywinrt) | MIT |
| [NumPy](https://github.com/numpy/numpy) | BSD-3-Clause and others |
| [Pillow](https://github.com/python-pillow/Pillow) | MIT-CMU |
| [pywin32](https://github.com/mhammond/pywin32) | PSF |
| [PyInstaller](https://github.com/pyinstaller/pyinstaller), used to build the `.exe` | GPL-2.0 with an exception for the apps it builds |

These packages bring in others under MIT, BSD, Apache-2.0, MPL-2.0 and PSF licences.

SkyHover uses Qt without changing it. You can replace the Qt version: change it in the Python environment and run from source, or rebuild the `.exe` with `build_exe.py`.

## Speech models

These are not in this repository. SkyHover downloads them to your PC.

| Model | Licence |
|---|---|
| [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) by NVIDIA, [converted to ONNX](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx) by istupakov | CC BY 4.0 |
| [Supertonic 3](https://huggingface.co/Supertone/supertonic-3) by Supertone | BigScience Open RAIL-M, which forbids some uses, such as deceiving or harming people |

The interface was inspired by [Hover](https://github.com/markkashef/hover).
