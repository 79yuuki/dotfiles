# 前提の台帳

見直しのたびに、各行の出典を開いて確かめ直し、確認日を更新する。変わった行は書き換え、それに頼っていた打ち手（`SKILL.md` の表、`scripts/usage_report.py` の `PRICES`、設定）も見直す。「確かめ方」は、ページの本文で照合したか（本文）、要約しか見ていないか（要約）、手元の Claude Code の設定スキーマで見たか（手元）を書く。

| 前提 | 内容 | 出典 | 確認日 | 確かめ方 |
|---|---|---|---|---|
| plan の上限の数え方 | cache read・cache write・入力・出力が上限にどう重み付けされるかは公開されていない（未確認）。長い会話は、呼び出しのたびに全履歴を cache の料金で読み直すので、上限を速く減らす | https://code.claude.com/docs/en/costs | 2026-12-02 | 本文 |
| 5 時間と週次の上限 | Pro と Max は 5 時間と週次の上限があり、Claude と Claude Code で共有する | https://support.claude.com/en/articles/11145838 | 2026-12-02 | 要約 |
| API の価格（USD / MTok） | Opus 5.5: 入力 4・出力 20・cache read 0.20（0.05x）。Sonnet 5.5: 2・10・0.10（0.05x）。Fable 5.2: 8・40・0.20（0.025x）。Haiku 5.5: 0.10・0.50（10 万 token を超える prompt は 5 倍）。cache write は 5 分が 1.25x、1 時間が 2x | https://platform.claude.com/docs/en/about-claude/pricing | 2026-12-02 | 本文 |
| 1M の文脈の料金 | Claude 4.6 以降（Haiku 5.5 を除く）は、200K を超えても同じ単価 | https://platform.claude.com/docs/en/about-claude/pricing | 2026-12-02 | 本文 |
| 自動 compact の窓 | 既定の `auto` は、1M の文脈を持つ今のモデルで 400K（約 367K で compact）。v2.1.334 より前の版は 1M（約 967K）。`/autocompact`、`autoCompactWindow`、`modelSettings.<model>.autoCompactWindow`、`CLAUDE_CODE_AUTO_COMPACT_WINDOW` で変える | https://code.claude.com/docs/en/model-config | 2026-12-02 | 本文 |
| effort の既定 | Opus 5.5・Sonnet 5.5・Haiku 5.5・Fable 5.2 は `medium`。`xhigh` は「より深い推論、より多い token」。user settings の top-level `effortLevel` は Opus 5.5 には効かず、モデルごとの `modelSettings` に保存した値が効く | https://code.claude.com/docs/en/model-config | 2026-12-02 | 本文 |
| cache の寿命 | plan の範囲内では、main の会話が 1 時間、subagent・workflow・compaction などは 5 分。`promptCacheTtl` と `subagentPromptCacheTtl` で変える。上限を超えて利用クレジットを使うと、main も 5 分になる | https://code.claude.com/docs/en/prompt-caching | 2026-12-02 | 本文 |
| cache が切れる操作 | モデルの切り替え、MCP の追加と削除、Claude Code の更新などで、次の呼び出しが全体を書き直す | https://code.claude.com/docs/en/prompt-caching | 2026-12-02 | 要約 |
| 多エージェントの量 | 多エージェントは会話の約 15 倍の token を使う（研究用システムでの測定） | https://www.anthropic.com/engineering/multi-agent-research-system | 2026-12-02 | 要約 |
| workflow の量 | workflow は、同じ仕事を会話で進めるより多くの token を使い、plan の使用量に数える。規模の目安は `workflowSizeGuideline` | https://code.claude.com/docs/en/workflows | 2026-12-02 | 要約 |
| skill の一覧の大きさ | skill の一覧は、文脈の窓の 1%（文字数）まで使う（`skillListingBudgetFraction`、既定 0.01）。1 件の説明の上限は `skillListingMaxDescChars`（既定 1536）。`skillOverrides` で一覧から外せる | 手元の Claude Code 2.1.332 の設定スキーマ | 2026-12-02 | 手元 |
| コネクタと MCP を外す設定 | `disableClaudeAiConnectors`（claude.ai のコネクタを読み込まない）と `deniedMcpServers` がある | 手元の Claude Code 2.1.332 の設定スキーマ | 2026-12-02 | 手元 |
| 休止中の compact | `idleCompaction`（既定 true）。長い会話を、休止中に cache が切れる前に要約する | 手元の Claude Code 2.1.332 の設定スキーマ | 2026-12-02 | 手元 |
