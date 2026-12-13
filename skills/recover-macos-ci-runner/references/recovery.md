# 復旧・照合手順

## 対象と原本

対象 host/owner/repo、Runner ID・名前・labels、CI user/UID、GUI domain `gui/UID`、runner LaunchAgent label、runner root、PR 番号を記録する。helper 使用時は設置時の固定設定と control socket を確認する。名前だけで他リポジトリや別 Runner を選ばない。対象の設定記録を読めない場合は推測して再起動しない。

GitHub は管理者側の `gh` または接続済み GitHub ツールで読む。`gh auth status` が sandbox 内で失敗したら、利用できる管理者側のローカル環境や許可された昇格経路で再確認してから原因を判定する。観測失敗を Runner offline と扱わない。GitHub 認証・token を helper、CI user、チャットへ渡さない。

作業ログは作業先の指示に沿った一意な private ディレクトリへ保存する。Git checkout 内に作る場合は Git の除外を確認する。API 原本には認証 header を含めない。helper から返る定型イベント以外の Runner 生ログ、process argv/env、credentials を無差別に収集・表示しない。

## 復旧の順序

1. 対象を固定し、CI ユーザーの GUI ログインを確認する。対象 UID の `gui/UID` domain、本人のログイン記録（`who` の console 行など）、helper の manageruid を照合する。前面ユーザーが管理者でも背景の CI セッションは維持できる。helper の不通、権限エラー、UID のプロセスの有無だけでは未ログインと判定しない。観測不足は下記の管理者経路で補う。
2. 未ログインを確認したら、実際の短名を入れて「この Mac で〈CI ユーザー〉に GUI ログインしてください。ログアウトせず、高速ユーザ切替で管理者に戻り、このチャットにお知らせください」と案内する。パスワードは Mac で本人が入力する。返答後に第 1 項から再確認する。ログイン前の状態で変更を決めず、自動起動・再接続を待つ。
3. 下記の GitHub とローカルの観測を更新する。対象 job が動作中なら保護する。登録が見つからなければ [再登録手順](reregister.md) の判定を優先し、旧登録では起動しない。登録が一致して online なら割当とローカルの整合を確認する。offline の場合は下記の判断表で未ロードとロード済みを分ける。
4. 各操作後は 15–30 秒間隔で最大 5 分、対象サービス・PID・UID、該当 ID の online 状態、job と Worker を再観測する。復帰したら直ちに最終確認へ進む。再登録後は新 ID を使う。明確に別の原因が残れば最新の観測からその原因に限って次の処置を選ぶ。例えばログイン後も登録が消えていれば再登録し、新 ID を確認してから読み込む。
5. 同じ復旧中に同じ変更を繰り返さない。操作・対象・結果を記録し、再診断で観測期限を延ばさない。成否不明、競合、権限不足、期限切れ、進展なしなら変更を止め、確認済みの段階と残条件を報告する。診断のみの依頼では操作せず、必要な本人操作と次の処置を説明する。

## GitHub の読取と最新 head の特定

以下はすべて GET。`HOST`・`OWNER` 等は確認済みの値で置き換え、shell 用に引用する。`-f` / `-F` を追加する場合も `--method GET` を維持する。リストは `--paginate` で最終ページまで取得し、複数ページの JSON はページごとに解釈する（単一 JSON object として読まない）。接続済みツールを使う場合も全ページを読む。

```bash
gh api --hostname "$HOST" --method GET "repos/$OWNER/$REPO/pulls/$PR"
gh api --hostname "$HOST" --method GET "repos/$OWNER/$REPO/actions/runners/$RUNNER_ID"
gh api --hostname "$HOST" --method GET --paginate "repos/$OWNER/$REPO/actions/runners?per_page=100"
gh api --hostname "$HOST" --method GET --paginate "repos/$OWNER/$REPO/actions/runs?per_page=100"
gh api --hostname "$HOST" --method GET "repos/$OWNER/$REPO/actions/runs/$RUN_ID"
gh api --hostname "$HOST" --method GET --paginate "repos/$OWNER/$REPO/actions/runs/$RUN_ID/jobs?filter=latest&per_page=100"
gh api --hostname "$HOST" --method GET --paginate "repos/$OWNER/$REPO/actions/runs/$RUN_ID/attempts/$ATTEMPT/jobs?per_page=100"
gh api --hostname "$HOST" --method GET "repos/$OWNER/$REPO/actions/runs/$RUN_ID/pending_deployments"
gh api --hostname "$HOST" --method GET "repos/$OWNER/$REPO/git/ref/pull/$PR/merge"
```

一覧から `completed` 以外の run を取り出し、関係する run について全 job と attempt を確認する。古い attempt の Worker と最新 attempt の job を混同しない。API のフィルタは大量履歴で取得上限があるため、フィルタした結果が上限に達した場合は created 範囲を分割し重複 ID を除く。観測途中に追加・完了した run があるため、操作直前に active run/job を再取得する。organization 共用 Runner なら割当可能な他リポジトリの job も必要であり、その観測権限がなければ busy の原因を否定できない。

PR API の `head.sha` を **最新 PR head** として、`base.sha`、PR 番号、取得時刻と一緒に記録する。run の `event`、`pull_requests` の PR 番号・head/base 情報、`head_sha`、workflow path、run ID、`run_attempt`、作成時刻を照合する。PR association がない場合に同じ branch 名だけで対象 run と断定しない。別 PR・fork の同名 branch を排除する。

`pull_request` の `GITHUB_SHA` は通常 `refs/pull/PR/merge` のテスト用 merge commit であり、PR head と同一とは限らない。`pull_request_target` は base 側の context になる。run の `head_sha` と最新 PR `head.sha` の単純一致だけで有効・無効を判定しない。run の PR association、実行時の head/base、対応する merge commit の親を必要に応じて `GET repos/OWNER/REPO/git/commits/SHA` で照合する。現在の merge ref は base/head 更新で変わり、過去 run の checkout を証明しない。workflow の `actions/checkout` の `ref`、checkout step の解決済み SHA / Git HEAD から **実際の checkout SHA** を別に記録する。参照用 workflow は run が使った revision の `GET repos/OWNER/REPO/contents/.github/workflows/FILE?ref=SHA` で読み、現在の作業ツリーだけを根拠にしない。

開始時・再起動/キャンセル等の変更直前・最終確認時に PR API を読み直す。head が変わったら、旧 head を保護・中止する既存承認の範囲と最新 run を見直し、最新 head の開始確認へ対象を移す。古い head の job 開始だけで完了しない。

公式参照: [workflow runs API](https://docs.github.com/en/rest/actions/workflow-runs)、[workflow jobs API](https://docs.github.com/en/rest/actions/workflow-jobs)、[PR event の SHA](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)、[concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)。実行先の GitHub バージョンでサポートされる API を確認する。

## ローカル状態との判断表

### `status` と `logs` の読み取り

helper が設置済みなら、管理者側の Python 3.9 以降の実体の絶対パスを `PYTHON` に設定する。Python 候補を `-I -B -c 'import os,sys; print(os.path.realpath(sys.executable)); print(sys.version_info[:3])'` で実行して版と実体を確認できる。`SKILL_DIR` はインストール済みのこのスキルの絶対パスであり、`CLIENT` はその中の `scripts/recovery_client.py` の絶対パス。`CONTROL_SOCKET` と `CI_UID` は照合済みの設置記録から取得する。設置時の manifest の `socket`、config の `ci_uid`、現在の対象 UID と照合する。

```bash
CLIENT="$SKILL_DIR/scripts/recovery_client.py"
"$PYTHON" "$CLIENT" --socket "$CONTROL_SOCKET" --server-uid "$CI_UID" --op status
"$PYTHON" "$CLIENT" --socket "$CONTROL_SOCKET" --server-uid "$CI_UID" --op logs
```

`status` は固定対象の launchctl state/PID/last exit、CI UID の限定 process 情報を返す。`target` が想定する `gui/UID/LABEL`、`manageruid` が想定する CI UID と一致することを確認する。`logs` は固定 `_diag` 内から上限を設けた定型イベントを返す。取得時刻と進捗の差を比較し、過去のエラー一件、`busy: false` 一件、PID だけを根拠に動作中 Worker を止めない。

| 観測 | 判断と次の操作 |
| --- | --- |
| GitHub job が対象 `runner_id` で `in_progress`、対応 Worker と step の進行あり | 正常実行を優先。再起動しない。遅いだけの場合はテストやビルドの進捗を確認する。 |
| Worker が残るが job は完了、同じ attempt に対応し、新しい job 割当なし | 残留候補。active job 全ページ、Worker の親子関係・CI UID・時刻を再照合。対応不明なら停止せず未確認扱い。必要性と依頼範囲が確定後、対象 label の再起動を選べる。 |
| session conflict / 既存 session の定型イベント、Listener 再接続、正常 job の裏付けなし | 最大 5 分・15–30 秒間隔で自然収束を観測。別の同一登録 Runner や重複 Listener を調べる。無差別 kill・再登録をしない。 |
| 旧 ID が 404、または一覧に見当たらない | [登録消失の判定・再登録](reregister.md) へ。未確定の間は変更しない。 |
| Runner offline、固定 LaunchAgent が失敗、対応する正常 job なし | GUI session 存在、ロード済みの固定対象と必要性を確認し、依頼範囲内なら一度再起動。GUI 未ログインなら本人のローカルログインが先。 |
| 登録一致・offline、固定 LaunchAgent が未ロード | [既存 LaunchAgent の読込](#既存-launchagent-の読込) を実施する。未ロードの対象に restart は送らない。 |
| plist 不在・破損・設定不一致 | 読込や再登録を止め、不足箇所と必要な構成修復を示す。自動生成・上書きはしない。 |
| 古い head の run が最新 run を阻害 | workflow の concurrency と run/attempt/head を確認。古いだけで cancel しない。具体 ID と理由を提示し、既存承認がなければ確認後にその run だけ cancel。 |
| head が観測中に更新 | 最新 head と run を再取得。旧 head の結果を完了条件にしない。新 head が未発火なら trigger/filters/承認待ちを調べる。 |
| queued、Runner online/idle、job の要求 labels が一致しない | `runs-on`、job `labels`、Runner labels と runner group/repository access を照合。再起動対象ではない。labels や group の変更は復旧範囲と承認を確認する。 |
| concurrency の pending/queued | 実行時 workflow の group と先行 run を確認。Runner の故障と決めつけない。concurrency 設定変更や cancel は別の変更として扱う。 |
| `needs` の先行 job 未完了、条件式による待機・skip | 依存 job と `if` を確認。Runner の再起動は不要。 |
| environment 承認、保護規則、待機タイマー、fork 初回承認待ち | pending deployments と GitHub UI の理由を確認。承認や bypass を自動実行しない。必要な本人操作を具体化する。 |
| API / helper 権限不足、時刻不一致、job/Worker の対応不明 | 状態は unknown。再起動・cancel を許可する証拠として扱わず、不足する観測を取得する。 |

## 既存 LaunchAgent の読込

対象の起動を含む復旧依頼でのみ実施する。helper は未ロード時に status 取得自体が失敗し得る。下記の管理者認証経路で、対象 CI の GUI context と UID の両方を指定して直接確認する。管理者側で検証済みの数値 UID、短名、単一 label、既存 plist の絶対パスを使う。

1. `launchctl print gui/UID` が成功し、同じ context で `launchctl print gui/UID/LABEL` が明示的に当該サービス不在を示すことを確認する。全文を保存・表示せず必要な行のみ抽出する。権限不足や一般的な非ゼロ終了は不在の証拠にならない。`launchctl print-disabled gui/UID` で対象が無効化されていれば勝手に有効化しない。
2. CI の `~/Library/LaunchAgents` 内の既存 plist を `plutil -lint` と `plistlib` で調べる。設置記録と .service、Label、CI ユーザー、WorkingDirectory、ProgramArguments の専用 runsvc.sh、RunAtLoad=true、環境・ログ出力先を照合する。別の Program や想定外の引数・設定がないこと、関連パスと親の所有者・権限・ACL、リンクの有無、runsvc.sh の実行可否を確認する。未確認・異常・無効化なら停止する。
3. 起動直前に CI UID で WorkingDirectory の `.runner` を [再登録手順の第 1 節](reregister.md) と同じ形式で限定読取し、agentId・agentName・gitHubUrl を設置記録（再登録直後は検証済みの新 ID と登録記録）および管理者 API の対象 ID・名前・host/owner/repo と照合する。読取不能・不一致なら停止する。続けて GUI・未ロード・plist と登録 ID・名前・repo・labels の一致、offline かつ busy=false、該当 PR head、全 active job と対象プロセスを再確認する。対象の Listener・Worker・子孫、更新中の処理、割当、競合がなく、観測が完全なときだけ進める。自動起動済みなら変更せず再診断する。
4. 下記を一度だけ実行する。管理者認証を先に済ませ、`asuser` に加えて CI UID に降格する。domain 全体の bootout、無条件の kickstart、他サービスの操作は行わない。

```bash
/usr/bin/sudo -n /bin/launchctl asuser "$CI_UID" \
  /usr/bin/sudo -n -H -u "$CI_USER" /bin/launchctl bootstrap "gui/$CI_UID" "$PLIST"
```

5. 終了コードにかかわらず [復旧の順序](#復旧の順序) の第 4 項へ戻る。失敗や応答消失時はロード状態を直接確認し、再送しない。ロード成功だけでは復旧完了にしない。ロード済みでも起動直後に終了した場合は終了コードと限定ログを確認し、原因不明のまま再起動を重ねない。

## 再起動と run キャンセルの境界

再起動は **特定された一つの `gui/CI_UID/LABEL`** のみ。正常 job がないこと、残留または不調の裏付け、ユーザー依頼の対象範囲を操作直前に再確認する。killall、UID 全体の kill、GUI domain 全体の bootout、他リポジトリの Runner の停止、登録削除・再登録、macOS 再起動を代替手段として実行しない。Worker の残留を停止する必要があっても、その PID/UID/親子関係・対応 job を示し、対象 label 再起動で残ったものは別の停止操作として承認範囲を判断する。

client の接続・送信 timeout はそれぞれ 3 秒、応答の総期限は 35 秒（server の最大 10 秒の観測 3 回を考慮）。request は 1 KiB 以下で `{ "op": "status|logs|restart" }` だけ。送信後に write 側を shutdown し、server は EOF までの要求を strict JSON として読み、応答後に close する。response は 256 KiB 以下の `{ "ok": bool, ... }`。重複 key、非有限数、壊れた JSON は拒否する。終了値は `0=ok:true`、`1=server ok:false`、`2=入力/peer/通信/応答不整合`。`restart` で `outcome_unknown:true`、または server の失敗が変更前と確認できない場合は成否不明であり再送しない。`ok:true` も要求の受理にすぎず復旧完了ではない。

再起動前に同じ helper から完全な status snapshot を保存する。`instance_id`、PID/UID/親子関係を記録し、`processes_truncated` が true なら終了確認の原本にはしない。helper は前回の成功 snapshot の旧 PID も追跡し、親が消え PPID=1 になった旧子孫を保守的に返す。

観測と依頼範囲が再起動条件を満たしたら、読み取り時と同じ変数で一回だけ送る。診断や試験目的の実 Runner への送信は対象外。

```bash
"$PYTHON" "$CLIENT" --socket "$CONTROL_SOCKET" --server-uid "$CI_UID" --op restart
```

再起動後は status と GitHub を 15–30 秒間隔で最大 5 分確認する。PID 変更、新 PID の CI UID、旧 Worker と子孫の終了、該当 Runner ID の online を別々に照合する。PID 変更だけで旧ビルド子孫が終了したと断定しない。前後の `instance_id` が一致し、`previous_snapshot_available` と `previous_snapshot_complete` が true、前後の process 一覧が完全である場合にだけ既知の旧 PID の不在を終了の根拠にできる。helper 再起動・snapshot 不足・取得失敗は旧子孫終了が未確認であり、既知の旧 PID だけを管理者経路の限定 `ps` で確認する。PID 再利用は残存または不明として扱い、安易に kill しない。ログの `scan_truncated` / `truncated` も部分観測であり、イベント不在を異常不在の証拠にしない。まだ残るなら勝手に再起動を繰り返さず、残留対象と影響を報告する。明確な server 拒否・cooldown でも盲目的に再送しない。

run cancel が必要なら run ID・attempt・PR/head・阻害理由・停止影響を示す。承認済みの具体 ID だけ `gh run cancel RUN_ID --repo HOST/OWNER/REPO` 等で一回送信し、GET で `completed` / `cancelled` を確認する。送信成功と停止完了を区別する。head 更新を理由に未承認の新しい run へキャンセルを拡張しない。応答が失われた場合も先に GET で確認し、機械的に再送しない。

## helper 未設置・利用不能時の管理者認証

helper 未設置なら従来の管理者経路を使える。GUI domain の単なる権限不足を Runner 不在と見なさない。承認された診断・対象 label 操作だけを、ローカル Terminal の非表示 `sudo` prompt または macOS 標準 `osascript ... with administrator privileges` の認証ダイアログで実行する。パスワードをチャット、コマンド引数、環境変数、ログ、スクリプトへ保存しない。認証が許可されない環境では停止し、実行権限を迂回しない。

実行する command は事前に具体化した絶対パスと個別 argv とし、CI UID/label は検証済みの固定値を使う。管理者認証の shell に未検証値や CI 所有コードを挿入しない。`sudo` を root の汎用 shell 起動に使わず、必要な launchctl 等に限定する。対象 GUI context が必要な command は `launchctl asuser CI_UID` と必要な CI UID への降格を個別に組み合わせる。root は CI home 内の script を実行・書込みしない。診断のため CI home 全域の ACL を緩めない。

helper の初回導入・allowlist 追加・設定変更が必要なら構築 skill の別工程として扱う。既存 client の認証失敗を理由に socket/設定の所有権や権限を緩めない。root 所有の code/config と runtime は初回管理者配置、helper は CI UID、client は許可管理者 UID という境界を保つ。caller の認証単位は UID であり、同じ管理者 UID の Codex 以外の process も呼べる。CI と同 UID の job による helper・Runner・runtime への干渉防止は保証しない。

## 最終確認と報告

対象 PR がなければ Runner の online と実行状態を報告し、ジョブを新規発火しない。対象 PR があれば最新 PR head を再取得し、対応する run/attempt と対象 job の `runner_id`・`started_at` を確認する。Runner 割当・ジョブ開始は「その job が対象 Runner に割り当てられ実行開始」、選択ジョブ成功は「テスト対象を選ぶ job 自体の conclusion が success」、テスト本体開始は「対応するテスト step が実行開始」として区別する。選択ジョブがない workflow では該当なしとする。checkout SHA の証拠が未取得ならその点も明記する。最新 head に対応する job が別 Runner で動いた場合、CI 開始と対象 Runner の選択確認を分ける。

報告には対象、原因または未確定理由、行った操作、キャンセル ID と承認根拠、最新 head/run/job、online/Runner 割当/選択ジョブ成功/テスト本体開始/全 CI の各到達点、期限内に残った条件を簡潔に含める。全 CI 成功は必要な job 群の完了結果を確認した場合だけ報告する。
