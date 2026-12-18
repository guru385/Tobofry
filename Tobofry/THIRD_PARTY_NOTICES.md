# Third-party notices for Tobofry

Tobofry (c) 2026 Dr. Gurumurthy. All rights reserved.
Tobofry's own code, prompts, design and logo are covered by the LICENSE file. The open-source
components below are NOT owned by Dr. Gurumurthy. They remain under their own licences, and
Tobofry uses them under those licences. Full licence texts come with each package and are
available at the links given.

| Component | Version | Licence | Copyright holder | Website and licence text |
| --- | --- | --- | --- | --- |
| PySide6 and shiboken6 (Qt for Python) | 6.x | LGPL-3.0 (also GPL-2.0/3.0) | The Qt Company Ltd. | https://www.qt.io/qt-for-python |
| Qt framework (bundled with PySide6) | 6.x | LGPL-3.0 | The Qt Company Ltd. and contributors | https://www.qt.io |
| Python runtime | 3.12 | PSF License 2.0 | Python Software Foundation | https://www.python.org |
| python-docx | 1.2 | MIT | Steve Canny and contributors | https://github.com/python-openxml/python-docx |
| python-pptx | 1.0 | MIT | Steve Canny and contributors | https://github.com/scanny/python-pptx |
| XlsxWriter | 3.x | BSD-2-Clause | John McNamara | https://github.com/jmcnamara/XlsxWriter |
| lxml (libxml2, libxslt) | 6.x | BSD-3-Clause (libxml2/libxslt: MIT) | lxml developers | https://lxml.de |
| pypdf | 7.x | BSD-3-Clause | pypdf contributors | https://github.com/py-pdf/pypdf |
| openpyxl and et_xmlfile | 3.1 / 2.0 | MIT | Eric Gazoni, Charlie Clark | https://foss.heptapod.net/openpyxl/openpyxl |
| requests | 2.x | Apache-2.0 | Kenneth Reitz and contributors | https://github.com/psf/requests |
| urllib3 | 2.x | MIT | Andrey Petrov and contributors | https://github.com/urllib3/urllib3 |
| certifi (CA certificates) | 2026 | MPL-2.0 | Kenneth Reitz; Mozilla | https://github.com/certifi/python-certifi |
| idna | 3.x | BSD-3-Clause | Kim Davies | https://github.com/kjd/idna |
| charset-normalizer | 3.x | MIT | Ahmed Tahri | https://github.com/jawah/charset_normalizer |
| truststore | 0.10 | MIT | Seth Michael Larson, David Glick | https://github.com/sethmlarson/truststore |
| keyring and jaraco.* helpers | 25.x | MIT | Jason R. Coombs and contributors | https://github.com/jaraco/keyring |
| Send2Trash | 2.x | BSD-3-Clause | Virgil Dupras and contributors | https://github.com/arsenetar/send2trash |
| NumPy | 2.x | BSD-3-Clause (parts 0BSD, MIT, Zlib, CC0-1.0) | NumPy Developers | https://numpy.org |
| pandas | 3.x | BSD-3-Clause | pandas Development Team | https://pandas.pydata.org |
| python-dateutil, tzdata | - | BSD-3-Clause / Apache-2.0 | dateutil and tzdata contributors | https://github.com/dateutil/dateutil |
| SciPy | 1.x | BSD-3-Clause | SciPy Developers | https://scipy.org |
| Matplotlib (with contourpy, cycler, kiwisolver, pyparsing, fonttools) | 3.x | Matplotlib License (PSF-based); BSD-3-Clause; MIT | Matplotlib Development Team and contributors | https://matplotlib.org |
| DejaVu fonts (bundled with Matplotlib) | - | Bitstream Vera / DejaVu licence | DejaVu fonts team | https://dejavu-fonts.github.io |
| Pillow | 13.x | MIT-CMU (HPND) | Jeffrey A. Clark and contributors | https://python-pillow.github.io |
| pyreadstat (ReadStat) | 1.x | Apache-2.0 (ReadStat: MIT) | Otto Fajardo; Evan Miller | https://github.com/Roche/pyreadstat |
| packaging, six, more-itertools, typing_extensions | - | Apache-2.0/BSD; MIT; MIT; PSF-2.0 | their contributors | https://pypi.org |
| WordNet 3.0 (offline dictionary, bundled) | 3.0 | WordNet 3.0 licence (permissive, free use with notice) | Princeton University | https://wordnet.princeton.edu/license-and-commercial-use |
| NLTK (reads WordNet) | 3.9 | Apache-2.0 | NLTK Project | https://www.nltk.org |
| pyspellchecker (English word list) | 0.8 | MIT | Tyler Barrus | https://github.com/barrust/pyspellchecker |
| PyInstaller bootloader | 6.x | GPL-2.0-or-later with bootloader exception | PyInstaller Development Team | https://pyinstaller.org |

## Qt and PySide6 (LGPL-3.0)
Tobofry uses Qt and PySide6 under the GNU Lesser General Public License v3. You may replace
these libraries with modified versions. Tobofry's build script (build_exe.bat) and its
GitHub workflow show how to rebuild Tobofry.exe with a different version of PySide6/Qt.
The source code of Qt and PySide6 is available at https://code.qt.io. The LGPL-3.0 text is at
https://www.gnu.org/licenses/lgpl-3.0.html.

## Online services
Tobofry can connect to OpenAlex, Crossref, PubMed/NCBI, Europe PMC, Semantic Scholar, DOAJ,
UniProt, PDBe, AlphaFold DB, Reactome, STRING, PubChem, ChEMBL, Lens.org, Zotero, GitHub and the
Citation Style Language styles repository (CC BY-SA 3.0), plus the AI provider you choose. These
services are not part of Tobofry. Their data and terms of use belong to their providers, and
you are responsible for following those terms (and for your own API keys).

## AI providers
Text produced by your chosen AI provider is governed by that provider's terms. Tobofry does not
include any AI model.
