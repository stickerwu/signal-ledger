import subprocess,unittest
from pathlib import Path

class UiTests(unittest.TestCase):
    def test_history_races_status_aging_and_elapsed_timer(self):
        result=subprocess.run(['node',str(Path(__file__).with_name('ui_regression.cjs'))],capture_output=True,text=True,encoding='utf-8',timeout=10)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
