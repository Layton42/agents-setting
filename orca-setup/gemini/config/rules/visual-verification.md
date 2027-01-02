---
trigger: model_decision
description: Visual verification for UI, diagrams, simulations, screenshots, or brand color checks using D:\Orca\orca-tools\visual_diff.py
---

# Visual Outputs & Verification

- Visual outputs (UI, diagrams, simulations): use reference images and inspect rendered screenshots before reporting completion.
- Combine before/after or multi-view captures into one contact sheet with `D:\Orca\orca-tools\visual_diff.py` (`diff`/`sheet`; 1–2 inspection passes max).
- Keep 1–2 held-out views (unused in the fix loop) for the final regression check, and measure specified brand colors with `visual_diff.py color`.
