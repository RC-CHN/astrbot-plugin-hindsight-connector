# Memory notebook

Sign in as the AstrBot Dashboard administrator. Under **Plugins**, open **Hindsight 长期记忆 → 记忆手账** and select a session at the top right. If the list is empty, use `/hmem enable` in the target conversation. The selector follows the plugin's exact UMO allowlist.

Select a session or schedule option with touch or the arrow keys. Press Enter to choose and Escape to cancel. Pick hours and minutes separately in 24-hour time. Tab and menu transitions follow your system’s reduced motion preference.

![Overview with sample records](../assets/overview.png)

| Tab | Use |
| --- | --- |
| 记忆概览 · Overview | Switch between 7 and 30 days of writes in UTC. Hover or tap a bar for daily counts. Select a type to browse its records, or expand the summary and pending queue. |
| 记忆浏览 · Browse | Search by text, filter by type or failed consolidation, then follow an observation through supporting facts to a stored source excerpt. |
| 关联图谱 · Graph | Select an entity to see co-occurrences, then open the associated memories. Drag a node to pin it or focus it and use the arrow keys. Drag the background to pan and use the plus and minus buttons to zoom. 复位 resets the layout and camera. Positions last until you leave the tab or switch sessions. |
| 召回测试 · Recall | Try a question with optional context and speaker information. Compare search timings, selected records and packed text. The last chat snapshot remains available separately. |
| 定时清理 · Scheduled cleanup | Preview candidates, inspect sources, configure a session schedule and review past runs. |

## Schedule a cleanup

![Cleanup controls with sample history](../assets/cleanup.png)

1. Choose a daily or weekly time in the displayed session time zone, with UTC as the fallback. Select the latest 50, 200 or 500 active memories.
2. Save with the schedule off. **立即扫描** previews candidates and updates local review history. It calls the selected review model if configured.
3. Compare each candidate with its source. **保留** dismisses a candidate. **归档** invalidates the memory in Hindsight. **恢复记忆** restores an archived memory. If a generated summary still includes the old fact, run `/hmem refresh`.
4. Enable the schedule and save. Check the next run time. By default, scheduled scans leave candidates for review.

All options start off. AI review sends up to eight facts individually to the selected AstrBot model, each with up to 6,000 characters of source text. Model suggestions always require human review. Automatic archival covers at most 20 duplicates per run. Both active records must still match in document, chunk, text, type, timestamps, participants and metadata. The optional consolidation retry covers **all failed items in the selected bank** and may use Hindsight's model.

AstrBot checks due schedules about once a minute. After downtime, missed slots result in a single catch-up run. Removing a session from the allowlist pauses its plan. To cancel future runs, turn the schedule off and save.

The local `memory.sqlite3` database stores plans per service and session, the last 20 reports, pending and archived excerpts and reasons, and up to 1,000 recently processed IDs. The chart shows up to 12 runs. Keep this database to restore archived records through the notebook.
