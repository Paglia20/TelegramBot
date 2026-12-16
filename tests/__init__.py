import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))  # il codice del bot sta in src/
logging.disable(logging.CRITICAL)
