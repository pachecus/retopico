import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from stop_words import StopWordsFilter

f = StopWordsFilter()

with open("sample_texts.txt", encoding="utf-8") as file:
    for line in file:
        line = line.strip()
        if not line:
            continue
        result = f.filter(line)
        print(f"IN:  {line}")
        print(f"OUT: {result}")
        print()
