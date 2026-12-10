---
name: poteto-orca
description: >-
  開発作業（実装・バグ修正・リファクタリング・性能・レビュー指摘への対応・PR の着地）を始める時の入口。pstack の poteto-mode を読み込んで従い、Claude Code と Orca での置き換えと、このリポジトリの上書き（役割ごとのモデル、別ベンダーの席、検証とマージのゲート、外部への送信）を足す。Not for 会話的な応答や 1 ファイルの軽微な修正、コード以外の調査・監査（evidence-driven-investigation）、Codex との対話そのもの（codex）。
---

# poteto-orca

開発の進め方の中心は pstack の poteto-mode（作者 Lauren Tan、MIT。plugin `pstack@dotfiles-pinned` として、レビューした commit に固定して入れている）。この skill は入口と上書きだけを持ち、手順の本体は poteto-mode とその playbook にある。

## 始め方

1. plugin の場所を決める: `P=$(jq -r '.plugins["pstack@dotfiles-pinned"][]? | select(.scope=="user") | .installPath' ~/.claude/plugins/installed_plugins.json)`。同じ項目の `gitCommitSha`（`.installPath` を `.gitCommitSha` に替えて引く）が `claude/settings.base.json` の pstack の `sha` と一致することも確かめる（項目が無ければ、確かめられなかったと報告に書いて進める）。plugin が見つからない・sha が一致しない時は、README の「Claude 設定の扱い」の手順で入れ直すよう報告に書き、下の上書きと CLAUDE.md の決まりだけで進める。
2. `$P/docs/harness/claude-code.md`（Cursor の名前を Claude Code に置き換える表）を読む。
3. `$P/skills/poteto-mode/SKILL.md` を読んで従う。仕事に合う playbook（`$P/skills/poteto-mode/playbooks/<title>.md`）を開き、手順を todo に写す。pstack の他の skill は Skill ツールでは呼べないので、`$P/skills/<name>/SKILL.md` を Read する。人が `/pstack:poteto-mode` と打った時も、この skill の上書きを足す。
4. 下の上書きを当てる。poteto-mode とぶつかる所は、こちらと CLAUDE.md が勝つ。

## 上書き

- **役割ごとのモデル。** 役割の行は `~/.claude/rules/pstack-models.md`（このリポジトリの `claude/rules/`）。機械的な仕事（検索・列挙・定型の変換・単純な実装・事実の突き合わせ）は `swarm workers` の行の Sonnet effort high（少し考える所がある時だけ xhigh）。仕様とデータの形を本体が決めた後の実装も単純な実装に数え、playbook の役割の行（Opus high）に関わらず Sonnet high で `pstack:poteto-agent` を起動する（poteto-mode の「モデルの家族を変えない」を上書きする）。設計を伴う実装は役割の行のまま。原因の分からないバグや性能の問題、敵対的な確認と最終レビューは、CLAUDE.md の基準どおり effort xhigh の subagent か worker に出す。Opus でも難しそうな上級の仕事（大きな設計の分かれ道、Opus xhigh でも通らない仕事）は、たまに `model: 'fable'` と `effort: 'xhigh'` に回す。poteto-mode の「Match the model to the job」が判断や定型の仕事で effort を下げる所は使わず、high を下限にする。Agent ツールでは `model` と `effort` を毎回書く。
- **検証役は Sonnet にしない。** poteto-mode は検証を `swarm workers` のモデルで走らせるが、ここでは検証役・判断・統合・敵対的な確認・最終レビューを、Opus の subagent か本体が持つ。effort は high で、敵対的な確認と最終レビューは xhigh（本体が high の時は xhigh の subagent に出す）。
- **別ベンダーの席は Codex。** Gemini の席（arena と interrogate のパネル、arena の cross-judge、2 つ目の意見）は、Claude Code では親のモデルに落ちて同じベンダーになる。その席は `codex` skill（`codex exec -s read-only`）か、Orca の Codex worker で埋める。
- **Codex のレビュー。** 完了を報告する前に 1 回、差分を Codex に見せる。PR を出す仕事では PR を出す前と追加の push の前で、PR を出さない仕事でも省かない（`codex` skill のゲート条件。3 ラウンドで収束しなければ方針を見直して聞く）。お金・DB スキーマやデータの移行・IaC・認証や権限・秘密情報・CI/CD・並行処理に触れる段階は、段階ごとに見せる。
- **worker.md の「kickoff の bar が全て」。** CLAUDE.md と codex/AGENTS.md の決まり（検証と QA の入口、PR 前の mutation testing、merge-gate）は、kickoff に書いていなくても bar に含む。
- **起動する agent への渡し方。** subagent でも Orca の worker（Codex を含む）でも、kickoff の 1 行目は poteto-mode の決まりどおり `Read <path>/worker.md before anything else.`、2 行目は「この skill（poteto-orca）の SKILL.md の絶対パスも読む。その上書きと CLAUDE.md・codex/AGENTS.md の決まりは worker.md より優先する」とする。検証だけを頼む agent にも渡す。止まる所と Codex のレビューの要否は、kickoff の本文にも 1 行で書く。
- **止まる所。** worker.md の 4 つ（deploy、データの削除、共有ブランチへの force-push、外の人へのメッセージ）に、持ち主が任せていない外部への送信を足す。poteto-mode の Autonomy にある「チームのチャットや ticket の更新は聞かずに進める」は使わない。
- **PR を出した後の仕事を Sonnet に任せる試し（12/10〜、次の週次の使用量の見直しで残すか決める）。** PR を出した後の CI の待ち、衝突の解消、小さな指摘の修正は、大きな文脈の本体でやらず、新しい Sonnet の subagent（`model: 'sonnet'`、`effort: 'high'`、description は `post-PR:` で始める）に任せる。kickoff には PR の番号・head・やることと、下の「CI の待ち」、push の前の決まり（Codex のレビュー、JS/TS なら mutation testing）を書き、衝突は rebase でなく merge で解かせる（force-push しない）。本体は subagent の差分を読み、CI は自分で `gh pr checks <n>` を 1 回読んで確かめる。設計に関わる指摘と、原因の分からない CI の失敗は本体が持つ。本体は呼び出しのたびに大きな文脈を読み直すので、PR の後の細かい往復を小さな文脈へ移すと費用が下がるかを見る。
- **CI の待ち。** Babysit や Shipping の watcher を使わずに CI の結果だけを待つ時は、sleep と確認を繰り返さず、Bash の `run_in_background` で `gh pr checks <n> --watch > <file>` を 1 回走らせ、終わりの通知を受けてから `gh pr checks <n>` を 1 回読む。check がまだ無いと即座に `no checks reported` で終わるので、push 直後は check が出てから始め、CI の無いリポジトリでは待たない。待ちの往復は 1 回ごとに大きな文脈を読み直し、実装 1 本あたり数 % を使っていた（`~/.claude/state/token-economy/impl-breakdown-2026-12-09.md`）。
- **マージと掃除は任された時だけ。** Shipping と Autopilot-full の playbook にある `gh pr merge`（`--auto` を含む）は、持ち主がその PR のマージを任せた時だけ行う。merge-gate の判定はマージの許可ではない。Worktree cleanup の playbook（`git worktree remove --force` と `rm -rf`）は、頼まれた時だけ使う。`make-bot-ui` は使わない（`curl | sudo sh` を含む）。
- **setup-pstack は走らせない。** 役割の行は `~/.claude/rules/pstack-models.md` に書かれ、その実体はこのリポジトリの `claude/rules/pstack-models.md`。setup-pstack はこのファイルを丸ごと書き換えるので、役割を変える時はリポジトリのファイルを直す。
- **PR の本文。** worker.md の見出し（Why / What changed / Scope / Tradeoffs / Blast Radius / Verification、40 行以内）を使う。Verification には CLAUDE.md の検証欄（証拠を取った head のコミット、実行したコマンドと結果、確かめていないこと）を書く。DB スキーマ・IaC・認証や権限・秘密情報・CI/CD に触れる時は、本文の先頭にそう書き、人のレビューを必須にする。
- **最終報告。** CLAUDE.md の「要対応 / 変更点 / 発見」で終える。poteto-mode の Writing the reply（主張ごとに根拠か measured / inferred / guess の札を付ける）は、その中で守る。
- **cursor-team-kit の道具。** `/deslop` は `simplify`（Claude Code の組み込み）。`control-ui` と `control-cli` は、プロジェクトの `verify*` skill（無ければ `create-verification-skill`）、画面は `playwright-e2e` と `exploratory-qa`、CLI は `run`。
- **Workflow ツール。** 人が頼んだ時だけ使う。並列は poteto-mode の swarm（Agent ツール）か Orca の worker で行う。

## Orca での置き換え

| Cursor / pstack | Orca / Claude Code |
|---|---|
| `Task` の subagent（会話の中の短い調べもの・編集） | Agent ツール。`model` と `effort` を明示する |
| cloud agent、Project worker、`environment: "cloud"`、長い仕事や無人の仕事（Autonomous run、Autopilot） | `orca orchestration worker-start --worktree new-child --agent claude --model <m> --effort <e>`。kickoff の 2 行は下の「起動する agent への渡し方」。モデルの選び方は CLAUDE.md |
| 別の担当への引き継ぎ | `orca orchestration send --to bot:<name> --type handoff`。返事が要る時は `--type question` |
| Babysit（PR の CI・レビュー・衝突の見張り） | bot は Orca の `watch-pr`（1 回きりの待ち。直すたびに張り直す）。bot でなければ playbook の `scripts/watch-pr/watch-pr` |
| Cursor Automations（routine、webhook、routine の起床） | `orca automations create`。時刻は `--trigger daily` や cron、GitHub のイベントは `--on "github.ci_failed in=<owner>/<repo>"` など。空振りは `--precheck` で減らす |
| `AskQuestion`、人が決めること | worker は `orca orchestration ask`。bot は `orca bot item add`（決めることと done-means を書く）。戻せる選択は聞かずに決め、何を選んだかと理由を書く |
| show-me-your-work の決定ログ、Pause safely の再開メモ、Session pickup | ファイルに残し、bot は item にも `orca bot item comment` で残す。再開する側は `orca bot item show` から読む |
| `.cursor/rules/*.mdc`、`pstack-models.mdc` | CLAUDE.md・codex/AGENTS.md・`~/.claude/rules/pstack-models.md`。bot ごとの決まりは各 bot の SOUL.md |
| Gemini の席 | Codex（`codex exec -s read-only` か `--agent codex` の worker） |
| Bugbot | GitHub のレビュー bot のコメントとして、1 件ずつ中身で判断する。Bugbot を起動・待機する手順は飛ばす |
| Cursor の上で pstack をそのまま動かす | `worker-start --agent cursor`（その Orca で Cursor の agent が使える時だけ） |

## 残す skill との分担

poteto-mode に同じ強さの物が無いので、次はこのリポジトリの skill を使う。

- 人が diff を読まずにマージしてよいか: `merge-gate`。shipping の verifier の PASS は着地の条件で、merge-gate は人が読む範囲を決める。
- テストが壊れを見つけるか: `test-quality`。テストを書く時の判定は principle-test-behavior-not-implementation、PR の前は `mutation-before-pr`。
- メイン導線を人が見る: `ux-walkthrough`。動いているアプリを触って確かめる: `exploratory-qa`。E2E: `playwright-e2e`。
- 順序・並行・状態遷移の正しさ: `formal-methods`（pstack の statechart と create-formal-verification-skill も使ってよい）。
- 変更が他で何を壊すか: `blast-radius`。テストの速さ: `test-performance`。
- token の使用量: `token-economy` と CLAUDE.md の「文脈に入れる物を絞る」。
