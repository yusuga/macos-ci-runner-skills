# ローカルでのキャッシュ削除手順

## 1. 対象と保守時間

過去の名前・UID・PID・UDID・一時 path を削除根拠にしない。OS から username / UID / GeneratedUID / home を確認し、GitHub host / owner / repository、Runner ID / name / labels、runner root、LaunchAgent の path / label / GUI domain と照合する。登録ファイルは秘密を表示せず、非秘密 identity とファイル属性だけを照合する。`.credentials*`、Keychain の内容、環境全体を取得しない。

対象 UID の他 runner と root を一覧化する。初版は runner root を `CI_HOME/actions-runners/固有名` に限定し、同一 UID に複数 runner を発見したら共有 cache を安全に限定できないため clean は変更なしで終了する。手動 Xcode / Simulator 作業、共有 cache の利用がある、または不明なら clean を保留する。対象自体が曖昧なら read-only 調査までに留める。

本人が新規 CI 投入を控える保守時間が前提である。既存の workflow は現在の runner 割当だけで判断せず、後続 self-hosted job が生じ得る run も確認する。timer / 外部投入元や他の投入者がこの前提を壊すと分かれば、service 停止前に変更なしで終了する。`busy: false` の一回観測や再検査回数で、未来の新規配送との race が解消したとは言わない。

## 2. 読み取りと preview

管理者の GitHub 認証を使い、対象 runner と、その登録 repository / organization の active / queued run および関連 job を全ページ取得する。runner の利用に関係する `queued`、`in_progress`、`waiting`、`pending`、`requested` 等を status 名の一部だけで落とさない。対象 runner を使い得る既存 run があれば clean を開始しない。API error / pagination 不完了 / 権限不足は観測不能であり idle ではない。sandbox で `gh auth status` が失敗した場合は、許可された昇格経路で再実行してから原因を判定する。認証が成功しても CI へ token / gh config を渡さない。

ローカルでは UID と親子関係付きの Listener / Worker、build / compiler / Python / Simulator 等の利用を確認する。PID 名一つでは所属や使用不在を確定しない。必要な path の owner・親・realpath・mount と保持物を分類する。preview のために workflow や job を新規投入しない。

preview は候補容量、保持 / 保留 path と理由、使用状況、元の service 状態、停止復帰予定を報告する。証跡保全のための移設、Simulator shutdown、runner 停止、設定変更は行わない。report 自体の作成以外に、対象 cache を変えない。

## 3. 停止前の記録と OS 操作

停止前に時刻と次を永続化し、中断時にも読み返せるようにする。

- 対象 identity と元の service load 状態、disabled override、online 状態、PID の UID / 実行 path / 親子関係。
- 対象 service 一つの domain / label / plist path、今回必要な停止方法、対応する元状態への復帰方法。
- GitHub と process の観測時刻・完全性、保守時間の前提、対象 manifest、保持対象の検証値。
- 現在工程、今回変更した状態、復帰試行と結果、report 保存先。

`launchctl print gui/CI_UID/LABEL` と `print-disabled gui/CI_UID` 等は、実行先の `man launchctl` と権限を確認して対象を限定して読む。`print` 全文には環境変数が含まれ得るため保存せず、必要な非秘密項目だけを抽出する。非ゼロ結果をすべて「未ロード」と解釈せず、権限不足・session 不在・timeout と区別する。

元から未ロード / 停止ならその状態を保ち、今回のために起動しない。元からロード中なら、操作直前に GitHub / Worker / native 作業を再照合し、特定された一つの `gui/CI_UID/LABEL` の停止だけを OS 標準操作で行う。実行先で対応が確認できた `launchctl bootout` / `bootstrap` を使う場合は domain 全体ではなく対象 service / plist に限定する。`svc.sh stop` を job を維持する drain と扱わず、CI 所有の `svc.sh` を root で実行しない。登録解除、plist 削除、ユーザーのログアウト、GUI 設定変更を行わない。

必要な管理者認証は macOS 標準ダイアログまたは Terminal の非表示 prompt で受ける。検証済みの絶対 path と個別 argv に限定し、root の汎用 shell や CI 所有コードの実行に広げない。`launchctl asuser CI_UID` は UID / HOME の降格ではない。対象 GUI context と CI UID の双方が必要なコマンドは、検証済みの CI UID / user への実行経路と個別に組み合わせる。認証不可なら中止し、ACL 緩和や passwordless sudo で迂回しない。

停止後は service の状態と Listener の停止を再読し、既知 Worker、残留する子孫、使用中 interpreter、別 native 作業の不在を確認する。停止コマンドの終了コードだけで削除へ進まない。job の新規開始や中断の可能性が観測されたら削除を始めず、元状態の復帰を優先し、影響を成否不明のまま隠さず報告する。残留 process を UID 全体の kill、killall、別 runner 停止で解消しない。

## 4. 保全と分類

停止確認後に再分類し、preview / manifest 作成時との差分を照合する。candidate と保持物の親子・同一関係は、パスの表記と各階層の device / inode を照合する。保持物と交差する、path が差し替わった、owner が異なる、不可読、symlink または別 mount を越える場合は該当対象を保留する。

Logs / xcresult / coverage / 失敗原本が candidate 内に混在する場合、既存の cache 外証跡保存先を確認する。CI user としてファイル一覧・論理 bytes・hash を記録し、コピー先の同値性と所有者を照合してから元の生成物の削除を許す。保存先・容量・権限・照合を確保できなければ該当親を丸ごと消さない。helper がこの保全に対応しない範囲は削除対象から外し、即席の削除スクリプトで補わない。`RUNNER_TEMP` では先にこの処理を完了する。

| カテゴリ | 削除条件 / 保持条件 |
| --- | --- |
| 標準 / job DerivedData | 自動採用は `CI_HOME/Library/Developer/Xcode/DerivedData` 配下の既知 Build / Index / compiler / module cache に限定。job / warm state / `.work-tmp` 等の生成物は `verified_regeneratable_paths` の再生成根拠が必要。Logs、xcresult、coverage、失敗原本を先に保全し、DerivedData 親全体を無条件には消さない。 |
| SwiftPM | 再取得経路を確認した repository / artifact cache。唯一の source やローカル入力は保持。 |
| uv / pip 等 | download / build cache と使用していない完了済み job venv。helper 実行 Python、管理 Python、現行 interpreter 本体は保持。 |
| actions tool cache | 再取得可能で使用中でない内容のみ。親ディレクトリの存在・owner・権限契約と管理ツール本体を維持。 |
| 完了済み job | build / venv / 確認済み再取得 fixture の生成物。素材、fixture 入力、Git checkout / `.git`、唯一の LFS 実体を保持。 |
| 廃止 warm state | 確認済み build / DerivedData / clean source snapshot のみ。evidence / salvages / recoveries / state を保持。 |
| `_work/_actions` | 対象 runner 停止、使用中 job 不在、再取得経路を確認した範囲のみ。checkout、入力、証跡との混在は保留。 |
| Simulator | CI UID 所有で用途と現行 prepare の再生成経路を確認した UDID のみ。次節の手順で扱う。 |
| 常に保持 | `.runner` / `.credentials*` / LaunchAgent / Keychain、runner 本体・bin / externals / 更新領域 / `_update` staging、Xcode / 共通 runtime、導入本体、`_diag`、ログ / xcresult / coverage / 失敗原本。 |

`Library/Caches` や Darwin user temp 全体の包括削除をしない。LFS は素材であり、無指定 pull、fetch-all、prune を行わない。根拠がある cache をサイズ・経過日数の下限で残さず、未知・共有・不可読は削除に寄せない。保留があれば全量成功としない。

## 5. Simulator

現在の CI UID の device 一覧と各 UDID の用途を照合する。現行 prepare script / 設定が同じ device type / OS で再作成できることを示せる端末だけを対象とし、過去の固定 UDID を流用しない。手動利用中、他 runner が利用、所有不明、再作成不明、証跡として必要な data は保持する。共通 runtime と他ユーザーの端末は対象外。

対象 UDID と再生成根拠を request に記録する。helper は CI UID と適切な GUI context で対象別に `xcrun simctl shutdown UDID` / `delete UDID` を使い、計測・削除結果を entry として出力する。`all` や device directory への直接 `rm` は使わない。未対応の対象、shutdown 失敗、再生成根拠や記録手段のない端末は保留し、agent の別コマンドで削除を補わない。

## 6. helper の実行境界

`scripts/cleanup_caches.py` は Python 標準ライブラリ中心のローカル分類・削除・検証用であり、GitHub 確認や runner 停止を自動実施しない。`scripts/render_report.py` は JSONL journal から report を生成する。管理者が管理する配布元の helper を確認し、CI user が実行できる既存の cache 外一意 staging に非秘密 request とともに渡す。個人 home の deny ACL を広げない。恒久 service や CI user への管理者権限を追加しない。

Python は CI UID で動く永続した絶対 path を選び、消す予定の venv / tool cache / checkout を使わない。必要なら管理者の標準認証から CI UID に降格して実行するが、root で helper を動かさない。request に管理者 token、password、Keychain 内容を含めない。CI 領域の不可読はアクセス権を広げず保留として report に残す。

request は JSON object とし、必須の `ci_user`、`ci_uid`、`ci_generated_uid`、`home`、`runner_root`、`runner_id`、`service_label` を現在値で設定する。helper は CI UID / `getpwnam` / home / `dscl` の GeneratedUID を照合する。以下は任意項目の書式例。対象に必要な項目だけを、現地で確認した値に置き換えて渡す。

```json
{
  "warm_state_namespace": "example-project",
  "protected_paths": ["保持対象の絶対path"],
  "verified_regeneratable_paths": [
    {"path": "対象の絶対path", "reason": "再取得可能性の根拠", "rebuild_command": "確認済み再生成コマンド"}
  ],
  "simulators": [
    {"udid": "現在照合したUDID", "name": "端末名", "runtime": "runtime識別子", "regeneration_evidence": "現行prepare経路の根拠", "disposable": true}
  ]
}
```

廃止 warm state も調べるときは、対象リポジトリの workflow やジョブのスクリプトで保存先を確認する。`CI_HOME/.local/state/<namespace>/ci-warm-smoke-v1` の実在と CI ユーザーによる所有を照合し、確認できた単一の名前空間を `warm_state_namespace` に渡す。例の `example-project` は架空の値。対象はこのディレクトリ配下に限る。名前空間は英数字で始まる単一のパス要素で、続く文字には ASCII 英数字と `.`、`_`、`-` を使える（全体で最大 255 文字）。証跡や state などの保護名は指定できない。省略時は warm state の探索と削除を行わない。指定した場合も、対象ごとの再生成根拠を `verified_regeneratable_paths` で渡す。warm state 配下の対象名はディレクトリに記録された表記に合わせる。例えば、実体が `Build` のディレクトリを `build` と指定して別の分類を適用することはできない。

Xcode 選択が必要なら `developer_dir` に検証済みの絶対 path を指定する。自動採用は `CI_HOME/Library/Developer/Xcode/DerivedData` 配下の既知 Build / Index / compiler / module cache と pip / uv cache に限定する。それ以外の job / warm state / `.work-tmp` 等の DerivedData / Build は、名前だけでは再生成可能と判断せず `job_cache_requires_regeneration_evidence` として保留し、`verified_regeneratable_paths` に根拠を明示した場合だけ採用する。例えば `source/tests/fixtures/DerivedData/Build` は fixture 入力であり、名称一致で削除対象にしない。SwiftPM repositories / artifacts、SourcePackages、tool cache 等も、単なる名前だけで許可せず同項目に再取得根拠を記録する。この request は削除分類の入力であり、使用不在や承認の証明にはならない。

helper の CLI は次の形。`CI_PYTHON` は削除対象外の実体、`CLEANUP` は確認済み helper、各入力 / 出力は今回固有の絶対 path。以下の cleanup 呼出を CI UID で実行し、必要なら標準認証から `sudo -H -u CI_USER` と最小環境を使う。Simulator に GUI context が必要なら `launchctl asuser CI_UID` と UID 降格を区別して組み合わせる。stdin の `-` は管理者 home の ACL を広げず非秘密 JSON を渡せる。

```sh
"$CI_PYTHON" -I -B "$CLEANUP" preview --request "$REQUEST" > "$PREVIEW_JOURNAL"
"$CI_PYTHON" -I -B "$CLEANUP" clean --bundle "$BUNDLE" > "$CLEAN_JOURNAL"
"$REPORT_PYTHON" -I -B "$RENDER_REPORT" --journal "$JOURNAL" --output-prefix "$REPORT"
```

`preview --request -`、`clean --bundle -` も利用できる。cleanup は stdout に JSONL を出す。stderr / exit code を別に記録し、失敗しても得られた journal を破棄しない。`render_report.py` は `.json` / `.md` を生成し、管理者側でも実行できる。`REPORT_PYTHON` / `RENDER_REPORT` も管理者が確認した実体を使う。

clean の bundle は `{ "plan": PLAN, "receipt": RECEIPT }`。`PLAN` は同じ呼出の preview の `begin` event に含まれる `plan` object を取り出し、手で削除 path を増やさない。保全移設後には preview を再実行し plan を作り直す。service 停止と停止後確認を終えてから、管理者の観測原本に基づき receipt を作成する。

receipt の `target` は request と同じ必須 7 項目の object。さらに `maintenance_window_confirmed: true`、`remote: {checked_at, active_runs: 0, queued_runs: 0, complete: true}`、`local: {checked_at, listener_stopped: true, worker_absent: true, shared_users_absent: true, other_runners_absent: true, observation_complete: true}`、`runner_state: {before, stopped_by_this_invocation, restore}` を含める。`checked_at` は ISO 8601 UTC、clean 時点で 120 秒以内とする。`restore` は今回停止して復帰が必要なら `pending`、元から停止なら `not_needed`。`before` には記録した元状態を入れる。receipt は外部認証や実観測の代わりにはならず、条件を通すために時刻や bool を捏造しない。

clean は同一呼出内の plan を使い、停止後の再照合を通った path だけを処理する。helper が扱えないカテゴリは保留し、別の `rm` で対象を広げない。中断・部分失敗を成功に読み替えず、残存量と復帰作業へ進む。

## 7. 復帰・中断と report

削除に失敗しても、保持物の照合と元状態への復帰を試みる。今回止めた元ロード中の service だけを元の plist / domain へ戻し、disabled override は変更しない。元 online なら GitHub online とローカル Listener を確認する。復帰失敗に再登録やユーザーログアウトを使わず、元状態・試した操作・error・現在状態・必要な再開条件を記録する。

helper の clean journal にある `runner_state.restore` は復帰前の `pending` / `not_needed` であり、helper が復帰したという意味ではない。agent が実際に観測した復帰結果を `{"event":"runner","state":{...}}` の 1 行 JSON object として clean journal の末尾へ追加し、`render_report.py` を新しい output prefix で再実行する。既存 report を意図して更新する場合だけ `--overwrite` を指定する。`state` には `before`、`stopped_by_this_invocation` と、元 online の対象が online 復帰したなら `restore: "verified_online"`、元から停止なら `"not_needed"`、失敗なら `"failed"`、未確認なら `"pending"` を記録する。加えて現在状態、観測時刻、実行した対象限定操作と error を非秘密の項目として残す。clean の finish が欠けた中断時も runner event を追記できるが、削除の完了を捏造する finish は作らない。renderer は復帰保留 / 失敗や不完全 journal を全量成功としない。

強制終了、電源断、制御 process の消失では自動復帰を保証しない。再開時は保存済みの元状態と現在の登録・service・process identity を再照合し、削除の再試行より復帰要否を先に判定する。古い PID や manifest をそのまま再実行しない。元から停止していた runner は停止を維持する。

成功・部分失敗・中断それぞれで JSON と Markdown report を生成・更新する。最低限、次を含める。

- 開始 / 終了 / 観測時刻、対象 identity、mode、工程、overall result、error / 保留理由と再開条件。
- 削除候補と `retained` のそれぞれについて、カテゴリ / path ごとの処理結果、before / after の logical bytes と allocated bytes、削除差分、残存量を記録する。不可読を含む測定不能は `unknown` とし 0 で埋めない。集計は「候補のみの残量」と「保留残量」を分け、さらに候補・保留を含む全追跡領域の残量を示す。全追跡領域は path の包含関係を除いて集計し、親とその子を二重計上しない。カテゴリ集計と path 明細を同時に残す。
- 対象 filesystem ごとの `df` 相当の空き容量 before / after / delta、測定時刻と単位。APFS clone / snapshot / 圧縮や並行書込みにより、`du` 相当の割当減少と `df` 増分が一致するとは限らない。両者を別指標とし、削除量を実空き増加と言い換えない。
- 通常の `protected_paths` の before / after 一覧・bytes / hash 照合と、登録 / 導入本体 / GUI 設定を変更していない確認。秘密の認証ファイルは helper の hash 入力へ渡さず、外側で `lstat` による属性照合を行う。秘密の内容や秘密由来の不要な dump を含めない。
- service の元状態、停止の要否と結果、今回の変更、復帰試行 / 結果、現在の online / Listener 状態。未観測は未確認とする。
- Simulator の対象 UDID と根拠、対象別処理結果 / 残存量、保留対象。service や simctl の外部操作も helper の分類結果と区別して記録する。

作業物は現在の checkout で Git 管理の対象外となる一意な作業ディレクトリにまとめる。CI user が管理者 checkout を読めない場合は ACL を変えず、既存の CI user 所有 cache 外 staging / 証跡保存先を使い、今回作った対象だけを後片付けする。後で必要な原本は既存の適切な証跡保存先へ残す。新しい週次 / 月次台帳や保存期限による自動削除は導入しない。

最終報告では削除対象と保留、論理 / 割当容量、実空き増加、保持物照合、runner 復帰を短く示し、JSON / Markdown 原本を参照する。runner online は CI 成功ではない。cold build / smoke は本人の依頼範囲で別に検証し、代表成功を全量 Unit / UI / E2E、署名、実サービスの成功に置き換えない。

## 付属テストの再実行

実 runner を操作せず、OS / API / Simulator 境界を mock した fixture のみを検証する。`MAINTENANCE_TEST_ROOT` と `TMPDIR` は書き込み可能な一時ディレクトリへ指定し、`python3 -B -m unittest discover -s SKILL_DIR/tests -v` を実行する。インストール先の隣に試験用 CI home を作らない。スキル形式を検証する場合は、PyYAML のある開発環境で Skill Creator の `quick_validate.py` にスキルのディレクトリを渡す。
