---
name: token-economy
description: >-
  Claude Code の使用量（plan の上限の減り）を、性能を落とさずに減らすための原因の調査と定期の見直し。ログを集計して前回と比べ、前提を一次情報で確かめ直し、案を 1 つずつ小さく試して残すか戻すかを決める。Use when limits are reached early, usage seems to grow, model or effort choices need review, or for the weekly usage review. Not for API の請求額やモデルの価格の質問だけ（claude-api）、skill や CLAUDE.md の重さの点検だけ（skill-portfolio-evolution）。
---

# Token Economy（性能を落とさずに使用量を減らす）

## 決まり

- **検証・レビュー・テストを弱めて token を減らさない。** 減らすのは、同じ仕事に要らない読み直しと書き直しだけ。
- **数字は自分で測る。** 「速くなった気がする」は、集計で時期と場所を特定してから原因を言う。セッションのログ（jsonl）は丸ごと文脈に読み込まず、`scripts/usage_report.py` に集計させる。
- **前提には出典と確認日を付ける。** 価格・compact の既定・cache の寿命・effort の既定は、Claude Code の版と共に変わる。`references/assumptions.md` の行を、見直しのたびに一次情報で確かめ直す。出典を確かめられない数字は「未確認」と書く。
- **手元の版で実在を確かめてから設定を書く。** `claude --version` と、設定のスキーマ（`/config`、公式の settings reference）を見る。
- **集計の数字・会話・bot やプロジェクトの名前は、公開リポジトリにコミットしない。** 保存先は `~/.claude/state/token-economy/`。

## 何が使用量を決めるか

1 回の呼び出しは、それまでの会話の全体を cache から読み直す。使用量はおおよそ「呼び出しの回数 × 1 回の文脈の大きさ」と、cache の書き込み（新しく足した分と、cache が切れた時の全体の書き直し）で決まる。出力と思考の token は、そのうちの一部にすぎないことが多い。

| 集計で見える兆し | 疑う所 | 打ち手の例 |
|---|---|---|
| `ctx/call` が大きい、`>200k` の割合が高い | compact が遅い、関係のない仕事を同じ会話で続けている | compact の窓（`autoCompactWindow`）、仕事の切れ目で新しい会話にする、広く読む調べものは subagent に任せる |
| `cache_w` が大きい、`rewrites`（1 回で 10 万 token を超える書き込み）が多い | cache の切れ。寿命より長い休み、モデルの切り替え（今の版では、既定の tool search の遅延読み込みなら MCP の出入りは切らず、Claude Code の更新は新しい会話から効く。`references/assumptions.md`） | 1 時間の cache の会話で、文脈が 10 万 token を超えたまま 1 時間を超えて待つ時は、1 回の待ちを 55 分以内に区切って起き直すか（`claude/CLAUDE.md`）、続きのメモを残して会話を終え、新しい会話で再開する。休止中の compact に頼れるのは条件を満たす時だけ（Claude Code は対話の画面の会話だけ、Orca は自前の設定で、裏の作業が開いている会話は飛ばす。`references/assumptions.md`）。会話の途中でモデルを替えない |
| 会話ごとの `tool_list` が多い | MCP サーバーの切断と再接続のたびに、ツールの一覧が会話に足し直される | 使わないコネクタを外す（`deniedMcpServers`。Claude Code が取得する claude.ai のコネクタを全部外すなら `disableClaudeAiConnectors`。書き方と場所ごとの外し方は `references/assumptions.md`） |
| `images` が多い | スクリーンショットが文脈に溜まる | 確かめる時だけ撮り、見た結果は文字で残す |
| `tool_result` が大きい | テスト・ビルド・ログの全文 | 失敗した箇所と要約だけを文脈に入れ、全文はファイルに残す |
| `calls` が急に増えた | 同時に動かす worker の数、レビューの往復、自動実行の空振り | 同時の本数の上限、自動実行の条件 |
| `output` と `think` が大きい | effort | 下げるのは、試行で性能を確かめてから |
| 会話の開始時から大きい | CLAUDE.md・AGENTS.md の重複、skill の一覧、MCP の説明 | `cclens overhead` と `cclens waste` で重い物を見る |

## 見直しの手順

1. **集計する。** 日ごとの推移を見て、場所ごとの集計は保存して前回と比べる（`--baseline` は同じ `--by` で保存した物だけを受け付ける。初回は空のままでよい）。

   ```sh
   d=~/.claude/state/token-economy; mkdir -p "$d"
   s=~/.claude/skills/token-economy/scripts/usage_report.py
   python3 "$s" --days 14 --by day,model
   for by in kind,role,model place,model; do
     python3 "$s" --days 14 --by "$by" --top 20 --save "$d/$(date +%F)-$by.json" \
       --baseline "$(find "$d" -name "*-$by.json" ! -name "$(date +%F)-*" | sort | tail -1)"
   done
   ```

   上位の会話（`top sessions`）は、文脈の平均と最大、compact の回数、tool_result・画像・ツール一覧の量を見て、なぜ大きいのかを 1 行で書く。中身を確かめる時も、`grep` と小さなスクリプトで必要な行だけを読む。
2. **前回と比べる。** 増えた場所とモデル、増え始めた日を特定し、その日の前後に変えたこと（Claude Code の版、モデル・effort・compact の設定、CLAUDE.md や skill の決まり、bot や worker の数、自動実行）を `git log` と `~/.local/share/claude/versions/` の更新日で突き合わせる。
3. **前提を確かめ直す。** `references/assumptions.md` の各行の出典を開き、変わっていないかを見て確認日を更新する。前回の確認日より後の Claude Code の changelog を読み、使用量・compact・cache・effort・subagent・workflow に効く変更を拾う。変わった前提は捨て、それに頼っていた打ち手を見直す。Web の調べものは、安いモデルの subagent に任せてよい。
4. **案を出す。** 案ごとに、効果（どの token が何割減るか。集計から見積もる）と、性能への影響を書き、次の 3 つに分ける。
   - (a) リスクが低く、すぐ入れてよいもの（使っていない物を外す、文脈に入れる物を絞る、公式の既定に揃える）
   - (b) 性能に影響しうるので、持ち主が選ぶもの。選択肢と推奨を付ける（compact の窓、effort、モデルの使い分け、同時の本数、cache の寿命）
   - (c) 見送るものと理由（検証を弱める案、効果が測れない案）
5. **小さく試す。** 1 回に 1 つだけ変え、同じ種類の仕事で前後を比べる。token と一緒に、性能の指標（テストの通過、レビューの指摘の数、やり直しの回数、人の差し戻し）を見る。設定は dotfiles の決まりどおり、`claude/settings.base.json` を PR で変える。
6. **残すか戻すかを決める。** 性能の指標が悪くなったら、token が減っていても戻す。決めたことは日付と理由と共に `~/.claude/state/token-economy/decisions.md` に書き、次の見直しで「まだ正しいか」を確かめる。

## 効果の見積もりの例

compact の窓を変える案は、会話ごとの文脈の伸び方を再生して試算できる。窓を超えた所で文脈が要約の大きさ（数万 token）に戻ると仮定し、main の会話の文脈の合計がどれだけ減るかを見る。要約の生成と、要約で落ちる細部は、別に書く。

## 定期実行

- 頻度: 週に 1 回、週次の上限がリセットされる 2〜3 日前。消費が速い週は、臨時にもう 1 回。
- 定期実行には、次の prompt を渡す。

  ```text
  token-economy skill の手順で、直近 14 日の Claude Code の使用量を見直してください。
  集計は scripts/usage_report.py で行い、jsonl を文脈に読み込まないこと。
  前回の保存と比べて増えた場所・モデル・日を特定し、references/assumptions.md の前提を一次情報で確かめ直し、
  古くなった前提と、それに頼っていた打ち手を書き出してください。
  案は (a)(b)(c) に分け、効果と性能への影響の見積もりを付けること。検証・レビュー・テストを弱める案は出さないこと。
  設定や決まりの変更は PR にし、マージはしないこと。数字と会話の特定は報告にだけ書き、コミットしないこと。
  ```
