---
name: codex
description: "Collaborate with Codex CLI for implementation planning, code review, and architectural decisions. Use when: discussing design approaches, seeking second opinions, evaluating implementation options, or when user mentions 'codex', 'Codex', 'Codexと相談', 'Codexに聞いて'. Triggers tmux-based interaction with Codex CLI."
---

# Codex CLI Collaboration Skill

tmux のペイン1 (右側) にいる Codex CLI と対話し、実装のプランニング・評価・レビューを行う。

## 動作ルール

1. **確認不要**: Codex への送信や返信のたびにユーザーの確認は取らず、自動で進める。3 ラウンドで収束しない時と、想定外の hook を見つけた時は、下の各節どおりユーザーに相談・報告する
2. **Enterキー確認必須**: 送信後に必ず capture-pane で Working 状態を確認、出ていなければ Enter 再送
3. **完了通知方式**: ScheduleWakeup や手動 sleep ではなく、`Bash run_in_background` の `until` ループで自動通知させる
4. **対話継続**: Codex からの提案・質問には必要に応じて返信


## ステップバイステップ・レビュー運用（推奨）

Claude Code がメイン実装を進め、右ペインの Codex が独立 reviewer として各ステップを確認する。ユーザーが「Codexにレビュー」「ステップごとにレビュー」「tmuxで左右ペイン」などと言った場合は、このモードを既定にする。

### レビュー単位
- **実装前:** 計画・分解・リスクと、失敗モード表（条件 → 期待する挙動）の抜けを Codex にレビューさせる。
- **各 task / commit 後:** diff と検証結果を渡し、次 task に進んでよいか確認する。
- **subagent 完了後:** subagent の成果物を controller が要約し、Codex に外部レビューさせる。
- **完了前:** 全体 diff、テスト結果、未解決事項を渡し、最終 verdict を得る。

### ゲート条件
- `❌ NEEDS FIXES` または BLOCK 相当の指摘が出たら、次ステップへ進まず修正して再レビューする。
- `⚠️ APPROVED WITH CONCERNS` は、懸念を解消または明示的にスコープ外/後続TODOへ切り分け、同じステップを再レビューして `✅ APPROVED` を得るまで進まない。
- `✅ APPROVED` なら次ステップへ進む。
- 指摘には再現手順（失敗するテスト、またはコマンドと出力）を求める。再現の無い指摘はそのまま直さず、こちらで再現を試みてから適用を決める（起こり得ないケースへの過剰実装を防ぐ）。
- 同じ変更で 3 ラウンド収束しなければ修正を重ねず、方針を見直してユーザーに相談する。収束しないのは、細かい指摘ではなく方針の問題であることが多い。
- 2 回目以降は、前回からの差分だけを渡す。範囲全体を読み直させると、前からあった問題が新しい指摘として出てくる。
- 答え済みの指摘を蒸し返さない。その差分が持ち込んでいない既存の問題は、このループでは直さず、別の変更に回す。
- 指摘は鵜呑みにせず、コードと仕様で確かめてから適用する。指摘ごとに、直すか、技術的な理由を添えて直さないかを明示する（黙って放置しない）。関連する修正は 1 コミットにまとめる（コミットごとにレビューが 1 回増える）。

### Codexに渡す最小コンテキスト
1. 現在の task 名 / plan ファイル / 直前の決定
2. `git diff --stat` と必要なら `git diff <base>...HEAD` の要点
3. 実行した検証コマンドと結果（未実行なら未実行と明記）
4. Codexに見てほしい観点（仕様準拠、過剰実装、テスト不足、異常系、セキュリティ、破壊的変更など）
5. 共有コードや依存の更新など、影響が diff の外に及ぶ変更は、先に `blast-radius` skill で安全の根拠を実行して確かめ、その結果を添える
6. 未コミットの作業ツリーを見せる時、レビュー後に同じ内容のままかを確かめたいなら、手動の `manual-review-digest/USAGE.md` を使う

## tmux が無い時のフォールバック（codex exec）

`$TMUX` が空、または tmux サーバーが無い時は、非対話の `codex exec` で同じレビューを行う。

1. 依頼文をファイルに書く（内容は下の質問テンプレートと同じ）。
2. Bash の `run_in_background` で次を実行し、完了通知後に出力ファイルを読む。

```bash
codex exec -s read-only -c model_reasoning_effort=high -C <repo> -o <out-file> - < <prompt-file>
```

- レビューは read-only sandbox で行い、ファイルを変更させない。reasoning effort は手元の設定が low でもレビュー時は high を明示する。
- 400 で「model is not supported」と出たら、`~/.codex/models_cache.json` の利用可能モデルを確認して `-m` で一時的に指定し、設定の不整合としてユーザーに報告する（設定ファイルは勝手に書き換えない）。
- macOS には `timeout` コマンドが無いので使わない。
- Superset の codex ラッパーは `--dangerously-bypass-hook-trust` を自動付与し、hook の信頼確認を飛ばす。実行前に `~/.codex/hooks.json` と有効な plugin の hooks を確認し、想定外の hook があれば実行せずユーザーに報告する。
- CLI の起動失敗、exit が 0 でない、出力ファイルが無い・空、のどれも承認として扱わない。エラーとして報告し、原因を直して再実行する。
- ゲート条件（`✅ APPROVED` まで修正→再レビュー）は tmux 版と同じ。

## ワークフロー

### Step 0: Codex CLI の確認・起動 (自動実行)

```bash
# ペイン1が存在するか確認
tmux list-panes -F '#{pane_index}' 2>/dev/null | grep -q '^1$'
```

**ペイン1が無ければ作成 (左右分割):**
```bash
tmux split-window -h
tmux send-keys -t 1 "cd $(pwd) && codex" Enter
```

**ペイン1の中身確認 (Codex 起動済みか):**
```bash
tmux capture-pane -t 1 -p -S -50
```

`> ` プロンプトが見えない場合は codex を起動して数秒待つ。

### Step 1: 質問送信 (paste → Enter → Working 確認)

**以下の Bash 呼び出しを **順番** に実行 (`&&` でチェーンしない):**

```bash
# 1. 質問を一時ファイルへ
cat > /tmp/codex_prompt.txt << 'PROMPT_EOF'
<質問内容>
PROMPT_EOF
```

```bash
# 2. tmux バッファ経由で paste (Codex 入力欄に投入)
tmux load-buffer /tmp/codex_prompt.txt && tmux paste-buffer -t 1 && rm -f /tmp/codex_prompt.txt
```

```bash
# 3. paste 完了を確認 (1 秒待ってから capture)
sleep 1 && tmux capture-pane -t 1 -p | tail -5
```
→ 投入した質問の末尾の数行が見えれば paste 成功。`Pasted Content N chars` のような placeholder のみが見える場合は paste 自体は完了している。`Explain this codebase` 等の placeholder のみが見える場合は paste 失敗 → 手順 2 をやり直す。

```bash
# 4. Enter キー送信
tmux send-keys -t 1 Enter
```

```bash
# 5. **送信確認** (paste-buffer のクセで Enter が消える事故が多い、必ず確認):
sleep 4 && tmux capture-pane -t 1 -p | tail -5
```
→ `• Working (Xs • esc to interrupt)` が見えれば確定送信成功。
→ `Explain this codebase` プレースホルダのみ / `> ` プロンプトのみ → **Enter が確定していない**ので再送:
```bash
tmux send-keys -t 1 Enter && sleep 4 && tmux capture-pane -t 1 -p | tail -5
```

**重要事項**:
- `send-keys Enter` は paste-buffer と **必ず別の Bash 呼び出し**で実行 (`&&` チェーンすると Enter が落ちる)
- paste 直後の `Create a plan?` ヒント表示は **Enter が確定していない**サイン。再送が必要
- `Explain this codebase` placeholder は Codex の入力欄が空になっている (= paste 反映後ではない)

### Step 2: 完了を待つ (bg 通知方式、推奨)

`ScheduleWakeup` で「N 分後にチェック」する従来方式は、cache TTL を浪費しやすく、レスポンスが遅くなる。代わりに `Bash run_in_background: true` で **`Working` 表示が消えるのを待つ** until ループを起動し、完了で自動通知させる:

```bash
# bg ループ: Codex の "Working (Xs • esc to interrupt)" 表示が消えるまで待つ
until ! tmux capture-pane -t 1 -p -S -10 | grep -q "Working ([0-9]"; do
  sleep 8
done
echo "CODEX_DONE_AT_$(date +%H:%M:%S)"
```
→ `run_in_background: true` で起動。Codex 完了時に自動 system 通知が届く。手動で polling する必要なし。

### Step 3: 結果取得

bg 通知が来たら capture して verdict を読む:

```bash
tmux capture-pane -t 1 -p -S -800 | tail -200
```

レビュー verdict (✅ APPROVED / ⚠️ APPROVED WITH CONCERNS / ❌ NEEDS FIXES) と各観点の評価が見える。

### Step 4: 対話継続

- 修正必要 → コード修正して再 commit、Step 1 から再投入
- 別意見/補足ある → 返信を Step 1 で投入
- ✅ APPROVED → 次のステップへ進める

### Step 5: 結論まとめ

合意した実装方針をユーザーに報告。

## 質問テンプレート

```
【背景】
<現在の状況・解決したい問題>

【現在のアプローチ】
<検討中の実装方針があれば記載>

【質問】
<具体的に聞きたいこと>
```

レビュー依頼の場合:

```
## 対象ステップ
<例: Task 2 / subagent: parser implementation / commit: abc1234>

## 対象 commit

```
<commit hash> <commit message>
```

## 実装内容まとめ

<変更概要>

## 検証

- pnpm test: <count>/<count> PASS
- pnpm typecheck: PASS

## レビュー観点

### 1. 次ステップに進んでよいか
仕様漏れ・テスト不足・破壊的変更・過剰実装があれば止めてください。

### 2. 異常系
列挙した失敗モードごとにテストがあり、assert が挙動を検査しているか。エラーを握りつぶしていないか（空の catch・広すぎる except・黙って既定値を返す）。漏れている失敗パスは、再現するコマンドか失敗するテストを添えて指摘してください。再現していない指摘は「未再現」と明記してください。

### 3. <観点>
<詳細>

### 4. <観点>
...

## 出力フォーマット

各観点を ✅ PASS / ⚠️ CONCERN / ❌ BLOCK で評価。
指摘は件数から始め、この差分が持ち込んだ問題と、前からあった問題（Pre-existing、ブロックしない）を分ける。同じ欠陥が複数あれば、箇所ごとではなく種類でまとめる。体裁や好みの指摘（Minor）は、価値の高いものを 5 件まで。
最後に総合判定: ✅ APPROVED / ⚠️ APPROVED WITH CONCERNS / ❌ NEEDS FIXES。
日本語で簡潔に。
```

## Claude Code の役割

- **コンテキスト提供**: リポジトリ構造、既存コード、命名規則を把握
- **設計レビュー**: アーキテクチャ準拠、レイヤー分離の観点で評価
- **品質チェック**: パフォーマンス、テスタビリティ、保守性の観点で検討
- **統合**: Codex の提案とリポジトリ文脈を統合して最適解を導出

## エラー対処 / よくあるトラブル

| 症状 | 原因 | 対処 |
|------|------|------|
| `Working` が出ない、`Explain this codebase` のまま | Enter が送信されていない (paste-buffer のタイミング問題) | `tmux send-keys -t 1 Enter` を再実行 |
| `Create a plan?` ヒントが見える | paste 後の Enter 未確定状態 | `tmux send-keys -t 1 Enter` で確定 |
| `no buffer` | 一時ファイル書き込み失敗 | `/tmp` の権限確認 |
| `can't find pane` | tmux 構成不正 | Step 0 を再実行 |
| paste 直後に `tab to queue message` 表示 | 入力欄に paste 済み、Enter 待ち | `tmux send-keys -t 1 Enter` |
| Codex セッション期限切れ | Codex CLI が exit | Step 0 で再起動 |

## 改善履歴

- **2026-05-09**: Enter 押し忘れ事故対策と bg 通知方式を追加
  - paste-buffer と send-keys Enter を必ず別 Bash 呼び出しに分離
  - paste 後 + Enter 後の各タイミングで capture-pane 確認を必須化
  - `ScheduleWakeup` polling 方式から `Bash run_in_background` の until ループ方式へ移行 (cache TTL 節約 + 完了即通知)

## 引数

$ARGUMENTS - Codex に送る質問や議題。会話の文脈を踏まえて質問を構築すること。
