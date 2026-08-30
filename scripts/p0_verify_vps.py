#!/usr/bin/env python3
"""VPS 部署验证: 官网确认强制闸三场景。"""
import sys
sys.path.insert(0, "/opt/vibedollar/scripts")
sys.path.insert(0, "/opt/vibedollar")
from merge_case_to_sub import _website_gate

print("VPS 三场景:")
print("  Kommodo:", _website_gate("Kommodo")[0])
print("  无案例库:", _website_gate("NonexistentProductXYZ123")[0])
print("  url空:", _website_gate("3ak track and field")[0])
