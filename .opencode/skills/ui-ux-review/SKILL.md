---
name: ui-ux-review
description: Use when building or reviewing any UI — catches generic AI-generated design patterns and enforces intentional design choices
---

# UI/UX Review Checklist

## Avoid these AI-slop defaults:
- Default purple/blue gradients with no brand reason
- Everything using rounded-full or the same border-radius everywhere
- Icon next to every single text label (pick only meaningful ones)
- More than 3 font sizes used on one screen
- Default shadcn spacing without adjustment
- Low contrast text (gray-400 on white, etc.)
- Excessive box-shadows on every card

## Always do:
- Establish ONE spacing scale (4/8/12/16/24/32/48/64) and stick to it
- Pick 2-3 font sizes max per view: heading, body, caption
- Use whitespace deliberately — err on more, not less
- One accent color, used sparingly, not everywhere
- Check contrast ratio meets WCAG AA minimum

## Process:
1. Screenshot or describe current UI
2. Identify which slop patterns from above are present
3. Fix spacing scale first, then typography, then color
4. Re-check against the avoid-list before calling it done
