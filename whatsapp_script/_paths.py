"""
whatsapp_script/_paths.py
=========================
Chemins communs du script WhatsApp, à importer en premier dans chaque module : ajoute facebook_script/ en fin de
sys.path pour réutiliser share, visuals, countries et scraper (en lecture, jamais modifiés par ce script).

OUTPUT_DIR est toujours lu à l'appel (_paths.OUTPUT_DIR), jamais copié par « from _paths import OUTPUT_DIR » :
les tests le redirigent vers un dossier temporaire.
"""

from __future__ import annotations

import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
FB_DIR = PROJECT_ROOT / "facebook_script"
OUTPUT_DIR = PROJECT_ROOT / "downloaded_files" / "whatsapp_share"

if str(FB_DIR) not in sys.path:
    sys.path.append(str(FB_DIR))
