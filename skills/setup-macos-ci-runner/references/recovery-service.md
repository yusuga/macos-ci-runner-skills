# 復旧補助 LaunchAgent の設置・追加

新規構築後、または既存 runner へ補助だけ追加するときに読む。補助追加では CI ユーザー作成・runner 登録/token 発行・runner plist/`.path` 変更・runner 再起動・OS 設定変更を行わない。通常の構築依頼だけで追加するのではなく、日常の認証不要な復旧口を設置する依頼の範囲を確認する。スキル作成だけの依頼を本番設置の承認としない。

## 対象と Python

今回の具体指定と現在の UID/home、GitHub の host/repository/Runner ID/name、`.runner` の `agentId/agentName/gitHubUrl`、`.service` と runner plist を照合する。CI は非 admin の標準ローカルユーザー、GUI ログイン中であることを確認する。

`CI_USER` は対象 CI ユーザーの短名、`CI_UID` は `id -u "$CI_USER"` と `dscl` の `UniqueID` で照合した UID、`CI_HOME` は `dscl . -read "/Users/$CI_USER" NFSHomeDirectory` の home。`RUNNER_ROOT` は `.runner` と `runsvc.sh` を照合した配置先の絶対パス、`RUNNER_LABEL` は `.service` と plist の `Label` が一致する既存サービスの label とする。組み合わせは対象 GUI domain の登録と照合する。

`PYTHON_CANDIDATE` は管理者側で所有権と親パスまで確認した Python 候補の絶対パス。`launchctl asuser` で CI GUI context を指定し、`sudo -H -u` で別途 CI UID に降格して検査する。

```bash
(
  cd / && /usr/bin/sudo /bin/launchctl asuser "$CI_UID" \
    /usr/bin/sudo -H -u "$CI_USER" /usr/bin/env -i \
    HOME="$CI_HOME" USER="$CI_USER" LOGNAME="$CI_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
    "$PYTHON_CANDIDATE" -I -B -c \
    'import os,sys; print(os.geteuid(), os.path.realpath(sys.executable), sys.version_info[:3], sys.prefix, sys.base_prefix)'
)
```

出力で CI UID、バージョン 3.9 以上、仮想環境外であることを確認する。実体の親パス・所有権と、同じ CI context で実体を直接起動できることを検査し、その永続した絶対パスを `CI_PYTHON` に採用する。job の仮想環境、checkout、管理者個人の Homebrew、消去予定の tool cache は使わない。Python がなければ変更前に候補を案内し、無断導入・既存版の更新をしない。Xcode 配下の実体を選ぶ場合、その Xcode の削除・更新時に再確認が必要。

呼出ユーザーの短名と UID を特定し、`id -u` で確認した値を `CALLER_UID` として、本人指定または今回の管理者の採用根拠とともに記録する。root と CI 自身は allowlist に入れない。UID 認証は同じ UID の Codex と他のプロセスを区別しない。ユーザーを削除・再作成した場合は UID の再利用を確認して allowlist を見直す。

## 生成と初回配置

`PYTHON` は [構築手順](setup.md) で確認した管理者側 Python の実体の絶対パス。`SCRIPTS` は管理者が管理するこのスキルの `scripts` ディレクトリの絶対パス、`STAGING` は作業先のルールに沿って管理者が作った一意な private 作業ディレクトリの絶対パス。root 実行前は `PYTHON`、`SCRIPTS`、関連ファイルと親パスの所有権・ACL を調べ、CI が書き換えられないことを確かめる。パスワードはローカル Terminal の非表示 prompt または OS 認証ダイアログへ本人が入力し、保存・チャット入力をしない。

1. `render_recovery.py` で同じ入力から3形式を生成する。このコマンドは配置・起動を行わない。

   ```bash
   recovery_args=(
     --ci-user "$CI_USER" --ci-home "$CI_HOME" --ci-uid "$CI_UID"
     --caller-uid "$CALLER_UID" --runner-root "$RUNNER_ROOT"
     --runner-label "$RUNNER_LABEL" --python "$CI_PYTHON"
   )
   (
     set -e
     umask 077
     "$PYTHON" "$SCRIPTS/render_recovery.py" "${recovery_args[@]}" --format manifest > "$STAGING/manifest.json"
     "$PYTHON" "$SCRIPTS/render_recovery.py" "${recovery_args[@]}" --format config > "$STAGING/config.json"
     "$PYTHON" "$SCRIPTS/render_recovery.py" "${recovery_args[@]}" --format plist > "$STAGING/helper.plist"
   )
   ```

   複数の許可ユーザーは `--caller-uid` を繰り返す。manifest の `base`、`runtime`、`socket`、`config`、`script`、`helper_label`、`plistPath` と config の対象を照合する。plist を `plutil -lint` と `plistlib` で読み、確認済みの絶対 Python、`-I -B`、固定 code/config、runner と異なる helper label、Aqua、最小環境を確かめる。照合済み manifest の `plistPath` を `HELPER_PLIST`、`socket` を `CONTROL_SOCKET` として使う。値は JSON として読み、シェルコードとして実行しない。

2. root 所有の専用 bundle だけを初回認証で配置する。`sudo` の sandbox 制約は許可された経路を使い、passwordless sudo を追加しない。

   ```bash
   /usr/bin/sudo -v
   /usr/bin/sudo "$PYTHON" -I -B "$SCRIPTS/install_recovery.py" "${recovery_args[@]}"
   ```

   installer は固定 `/Library/Application Support/CodexRunnerRecovery/<対象のdigest>/` だけを操作する。全親の root 所有・755・ACL なしを要求し、symlink を拒否する。root code/config は444、runtime だけ CI 所有755。root は CI home に書かず、CI code を root 実行しない。既存 code/config は root 所有・単一 hardlink・444・内容完全一致だけを再利用し、上書きしない。既存 runtime は所有者と mode/ACL を検証し、root で再帰 chown/chmod しない。差分や途中失敗は部分配置を記録し、設置成功としない。無断更新を避けるため、変更導入時は別の検証済み配置・切替計画を立てる。

3. CI home/Library/LaunchAgents の親 owner・ACL・symlink を既存構築手順で確認する。生成 plist の stdin を管理者側で開き、CI UID へ降格して `open(path, 'xb')` 相当で排他的作成、CI 所有644にする。root の `cp/install` で CI home に書かない。既存 plist は無断上書きせず、内容一致・label・code/config・保存先を再読する。
4. CI UID の GUI context から **新しい helper の plist だけ** bootstrap する。helper が登録済みなら固定 program/config/UID を照合する。GUI 不在の場合は本人の GUI ログイン後に再開する。runner のサービスは操作の対象外。

   ```bash
   (
     cd / && /usr/bin/sudo /bin/launchctl asuser "$CI_UID" \
       /usr/bin/sudo -H -u "$CI_USER" /usr/bin/env -i \
       HOME="$CI_HOME" USER="$CI_USER" LOGNAME="$CI_USER" PATH=/usr/bin:/bin:/usr/sbin:/sbin \
       /bin/launchctl bootstrap "gui/$CI_UID" "$HELPER_PLIST"
   )
   ```

helper は root daemon ではなく CI UID の独立 LaunchAgent。runtime は CI 以外書込不可、socket は666で接続できても kernel の peer UID が許可リストと一致しなければ本文より先に拒否する。CI home 全体の ACL を緩めない。CI と同じ UID のジョブによる helper/runtime/runner への干渉を防ぐ隔離境界ではない。任意 command/path/service を依頼に含められず、helper 自身の再起動も受け付けない。

## 受入と撤去

元の呼出ユーザーから、追加の管理者認証を使わずに読取専用 checker を実行する。`CONTROL_SOCKET` は照合済み manifest の `socket` の絶対パス。設置記録に対象の host/repo/Runner ID、CI_UID、label、runner root とあわせて保存し、復旧時はその記録から取得する。

```bash
"$PYTHON" "$SCRIPTS/check_recovery.py" --socket "$CONTROL_SOCKET" --server-uid "$CI_UID"
```

これは status/logs のみを送る。peer UID、manager UID、個別応答を照合し、process/log の打切りは部分観測とする。runner の固定 target・PID と設置記録を recover client または安全な限定観測で別途確認する。未許可 CI UID からも同じ checker の読取が拒否されることを確認する。拒否されたことと単なる接続失敗を同一視せず、許可元での成功を対応させ、必要なら recover client の固定エラーを確認する。

再起動能力を確認する場合は、別の一意な dummy/helper を同じ CI GUI domain に短時間だけ配置し、元ユーザーから dummy PID 変更・CI UID・不正操作拒否・個別 bootout と専用ファイル撤去を確認する。dummy に対して本コードを使うには root code/config の専用一意 bundle を別途生成し、実 runner の config を切り替えない。実 runner の restart を模擬試験の代わりにしない。status 成功・構文検査だけで再起動実測済みとしない。

失敗時は自分が今回登録した helper の target/plist と manifest を照合し、helper のみ個別 bootout。CI plist は CI UID で除去する。root bundle は同じ manifest・owner・内容の専用物だけを対象に、停止後に整理する。共有 parent や他 runner の bundle は保持する。任意非zeroの `launchctl print` を不在と扱わず、権限不足・timeout は unknown。runtime や service の残存があれば成功にせず対象と再開条件を報告する。remove スキルによる将来のユーザー削除でも、この helper は runner 本体と別の LaunchAgent として調査・整理する。

公式根拠: [Apple の LaunchAgent](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html)、[getpeereid](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/getpeereid.3.html)、実行先の `man launchctl`。GUI UID での再起動可能性は実測と合わせて判断する。
