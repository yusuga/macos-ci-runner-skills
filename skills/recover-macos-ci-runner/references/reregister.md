# 登録が消失した既存 Runner の復旧

対象はこの Mac に残る、リポジトリ専用の永続 Runner。新規構築、移設、別リポジトリへの転用、既存のリモート登録の削除は行わない。以下は順に実施する。再開時は最後の節も先に読む。

## 1. 読み取りだけで対象と消失を確定する

- 既存の設置記録や過去の job と、CI 標準ユーザーの UID・home、専用ディレクトリ、plist の Label・WorkingDirectory・runsvc.sh、GUI domain を照合する。helper があれば管理者所有の `/Library/Application Support/CodexRunnerRecovery/*/config.json` の固定対象と [status / logs](recovery.md) も使う。helper では登録ファイルを読めない。必要なローカル認証は同手順の管理者経路で行う。
- CI UID で専用ディレクトリの `.runner` を UTF-8 BOM 対応で読み、重複キーのない JSON から正整数の agentId、agentName、gitHubUrl、workFolder のみを検査する。管理者側の履歴と旧 ID・名前・host/owner/repo を照合する。名前や URL だけから対象を決めない。カスタム labels は過去の登録記録から復元し、不明なら本人に確認する。job の要求 labels は全登録 labels を証明しない。
- 管理者の gh で [一覧と個別 GET](recovery.md) を同一 host・repo に対して実施。旧 ID が HTTP 404 **かつ** 一覧が HTTP 200 で全ページの件数・一意な ID 数が total_count と一致し、旧 ID も同名（大文字小文字違いを含む）もないことを確認する。旧 ID が現存し identity 一致なら通常の診断に戻る。別 ID の同名登録、対象不一致、認証・通信・ページ取得失敗、読み取り不能は変更せず調査する。経過日数や 404 単独で消失や削除理由を断定しない。
- GUI ログイン、既存サービスの状態、全 active job と attempt、対象の Listener・Worker・子孫を照合する。正常な稼働、更新中、実行中のプロセス、観測不足や競合があれば再登録しない。ユーザー切替時も CI はログアウトしない。GUI 未ログインならログイン後に再観測する。

## 2. 変更範囲と実行環境を確認する

対象 repo・旧 ID・名前・labels・配置先と、旧登録ファイルの退避と破棄、新 ID 発行、起動後に待機 job を受け得ることを示す。対象の再登録まで了承済みなら再質問しない。未了承なら同じチャットで承認を得る。診断依頼、helper の利用許可、再起動許可だけでは変更しない。

管理者のローカル Terminal で非表示の sudo 認証を済ませる。管理者所有の信頼できる作業場所から、検証済みの絶対パスを使う。CI は非管理者であること、親ディレクトリから対象まで所有者・権限・ACL・実体が適切で、予期しないリンクや第三者の書込権限がないこと、配布物の版と config.sh・runsvc.sh の信頼性を確認する。同じ UID の他ジョブや並行保守と競合させない。root で CI のコードを実行したり home に書き込んだりしない。

再登録前にも [既存 LaunchAgent の読込](recovery.md#既存-launchagent-の読込) の第 2 項で plist を検査し、無効化の有無を確認する。未ロードなら第 1 項で不在を確定する。変更直前に第 1 節と該当 PR head を再確認する。対象だけを CI の GUI context で操作する。ロード済みなら停止中と確認した単一の `gui/UID/LABEL` を launchctl bootout し、未ロードとプロセス不在を再確認。未ロードなら bootout 不要。補助サービス・他の label は操作しない。

## 3. 旧登録を隔離して一度だけ登録する

1. CI UID で同一ファイルシステムの専用 root 外に一意な 0700 ディレクトリを作る。旧 ID、退避先、対象ファイル名、各段階の成否を管理者側に非秘密の記録として残す。当該 [Runner 版のソース](https://github.com/actions/runner) で登録ファイルと環境変数入力への対応を確認する。通常の macOS 構成では `.runner`、`.credentials`、`.credentials_rsaparams` を対象とする。[移行用ファイル](https://github.com/actions/runner/blob/main/src/Runner.Common/HostContext.cs) の .runner_migrated や .credentials_migrated が残る場合、版やファイル構成が不明な場合は退避前に停止し、移行状態を調べる。CI 所有の通常ファイルでリンク数 1 と確認した対象だけを上書きなしで移動する。秘密ファイルの内容は取得・表示しない。`.env`、`.path`、`svc.sh` も再生成に備えて同様に退避し、元の有無を記録する。`.service`、plist、_work、キャッシュ、ツールは維持する。
2. 旧 ID と同名登録の不在、job・プロセスの安全を再照合する。以下は管理者側 Bash で検証済みの値を使う。GH は管理者側 gh の絶対パス、REPOSITORY は owner/repo、URL は照合済み HTTPS リポジトリ URL、WORK は既存の専用 root 内の相対作業先、LABELS はカスタム分のみ。既定 labels を使う通常構成に限定する。未検証の入力をシェル文字列に埋め込まない。

```bash
set +x
set -euo pipefail
unset GH_DEBUG
cd /
/usr/bin/sudo -v
"$GH" api --hostname "$HOST" --method POST \
  "repos/$REPOSITORY/actions/runners/registration-token" --jq .token |
  /usr/bin/sudo -n -H -u "$CI_USER" /usr/bin/env -i \
    HOME="$CI_HOME" USER="$CI_USER" LOGNAME="$CI_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
    /bin/bash -c '
      set -euo pipefail
      cd "$1"
      IFS= read -r token || exit 1
      [[ -n "$token" && "$token" != null ]] || exit 1
      export ACTIONS_RUNNER_INPUT_TOKEN="$token"
      unset token
      args=(--unattended --url "$2" --name "$3" --work "$4")
      if [[ -n "$5" ]]; then args+=(--labels "$5"); fi
      ./config.sh "${args[@]}"
    ' register "$RUNNER_ROOT" "$URL" "$NAME" "$WORK" "$LABELS"
```

[登録用の短期 token](https://docs.github.com/en/rest/actions/self-hosted-runners#create-a-registration-token-for-a-repository) はパイプから CI 側の登録プロセス内だけに渡す。argv・ログ・ファイル・チャットに残さない。管理者の認証は渡さない。helper の権限追加、config.sh remove、--replace、--disableupdate は使わない。

## 4. 新 ID を検証し起動する

- 新しい .runner を第 1 節と同じ方法で読み、旧 ID と異なる ID を記録。個別 GET と全件一覧で新 ID・名前・repo・既定およびカスタム labels・同名の一意性を確認する。想定外なら起動しない。
- CI UID で再生成された .env / .path / svc.sh の所有者・通常ファイル・リンク数 1 を確認し、今回生成されたものだけを別名で隔離し、元のファイルの有無・モード・内容を復元する。旧登録ファイルは戻さない。既存の PATH・ツール・plist の参照先を確認する。照合後、起動前に今回退避した旧認証情報と不要な退避ファイルだけを CI UID で破棄する。ディレクトリの一括削除は禁止。
- 新 ID を対象に [既存 LaunchAgent の読込](recovery.md#既存-launchagent-の読込) と再診断を行う。既にロード済みなら重複操作せず、対象 PID・UID と新 ID の online を照合する。即時に busy なら割当を確認し保護する。旧新 ID を設置記録に反映し、[最終確認](recovery.md) で新 ID を使う。

## 途中失敗・再開

処理を止め、最後に確定した段階、サービスのロード状態、退避先、旧新 ID と残条件を報告する。再開時は .env / .path / svc.sh の各退避・復元状態を含む記録と現物、全ページ、job、プロセスを再照合する。登録要求前の中断なら退避済みのものを重ねて移動せず、不足分だけ続ける。要求送信後の失敗・応答消失では token 発行や登録を自動反復しない。新 ID がローカルと API で一致すれば第 4 節の未完了部分から進める。片側だけの登録、壊れた JSON、所有者不一致、復元済みか不明なファイルは上書きせず停止する。起動失敗は新 ID のまま診断し、再登録し直さない。
