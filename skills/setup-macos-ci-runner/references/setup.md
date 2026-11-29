# 構築・診断手順

## 1. 実行先と入力の確定

この手順のコマンドは、構築依頼を受けた将来の実行用。スキルの作成・調査・試行だけの依頼では、ユーザー作成・token 発行・登録・OS 変更・ジョブ dispatch を行わない。対象はリポジトリ用の永続 Runner。organization / enterprise 全体用の Runner は初版の対象外。

### 最初の一括確認

会話の明示指定と最小限の読取情報を整理し、人が決める項目を一つの質問にまとめる。実行先の Mac 名・既存 CI ユーザー・Runner の有無を調べる。新規ユーザー作成か既存ユーザーへの追加かは今回の依頼と確認結果から決め、別の実行での選択を引き継がない。質問に必要な環境・remote・既存ユーザー・Runner の読取はできるが、候補の採用や構築準備の大量ダウンロードを先行しない。

| 項目 | 本人へ確認すること |
| --- | --- |
| CI ユーザー（必須） | 使用する正確な短名。新規／既存共用が未指定なら選択も確認する。表示名の希望も同じ質問で尋ね、希望がなければ短名から導出できる。短名を勝手に命名しない |
| 対象リポジトリ（必須） | 現在の Codex セッションに関連するリポジトリを remote 等から特定し、具体的な GitHub host と `owner/repo` を候補として提示して本人の回答を待つ。関連先がない・複数で曖昧な場合だけ登録先を尋ねる |
| Runner 名 | CI ユーザー短名と Mac の識別名が GitHub 管理画面で分かる名前を候補として提示し、希望があれば変更できる形にする。名前を一から考えるよう求めない。命名テンプレートは `{Mac識別名}--{CIユーザー名}`。Mac 識別名は実行先の ComputerName / LocalHostName を読み取り、Runner 名に適した文字へ正規化した候補を示す。機種や年式を推測して固定せず、Mac ごとに確認する。同名の Mac や同一ユーザーに複数の登録があり衝突する場合は、区別できる接尾辞などの候補を示して確認し、既存登録を置換しない。 |
| 対象 Mac（不明時だけ） | 対象 Mac が曖昧な場合だけ、どの Mac を構築するか確認する |

Runner の用途（既存 CI 用か接続確認のみか）と「信頼していますか」は定型質問にしない。通常の構築依頼はジョブを受け取れる状態まで整えるものと扱い、起動すると待機中や今後のビルド・テストがこの Mac で始まり得ることを簡潔に説明する。計画だけ・接続確認だけなど本人が指定した範囲は優先する。非管理者化、管理者の認証情報を渡さないこと、個人領域のアクセス制限、専用配置、配布物の検証は、構築の了承範囲で通常手順として行い、信頼についての回答を条件に省略しない。API・権限・workflow 等の調査は継続し、具体的な懸念が見つかった場合だけ、対象・影響・対応案と必要な判断を示して確認する。定型質問を省くことを、信頼済みという判定や GitHub 設定・依頼範囲外の変更への了承と扱わない。

作業時間・GUI 操作の都合・特別なツールや配置の希望を包括的に聞く項目は設けない。必要ツールと配置は環境・workflow からスキル側で決める。認証・GUI 操作は該当工程で案内し、稼働ジョブとの競合など具体的な支障が見つかった場合だけ、その解消に必要な事項を確認する。

CI 短名とリポジトリは、同じ構築について本人が具体値を指定・了承した発言があれば、その値と根拠を記録して再質問しない。未回答の間は読取・計画までとし、ユーザー作成・CI 領域への配置・token 発行・Runner 登録・設定変更へ進まない。一部が回答済みなら未回答項目だけをまとめる。

初回の質問には標準範囲も簡潔に添える。AC 本体スリープ防止、GUI ログイン時の自動起動、GUI 切替後の exact ID の online/idle 確認までを行い、password 要求設定は実行先の現在値を維持する。既存ユーザー・Runner の保護は共通方針だが、具体的な名前や「既存」の存在は読取確認済みの事実だけを述べる。未確認なら存在を断定せず、存在しない環境では既存 CI の名前を挙げない。パスワードをこの質問で収集しない。実際の認証・GUI 操作は必要な工程で案内する。

質問例（新規／既存の依頼に合わせて表現を変え、既に指定済みの項目は省略し、候補は読取後の実値へ置換）:

> 使用する CI ユーザーの短いユーザー名を教えてください。表示名にも希望があれば併せて指定してください。対象リポジトリは、このセッションに関連する `HOST/OWNER/REPO` でよいですか。Runner 名は `{Mac識別名}--{CIユーザー名}` の形式で、この Mac の実際の名前から候補を提示します。名前に希望があれば変更できます。パスワードは後のローカル非表示プロンプトで入力します。

Mac 名の取得には `scutil --get ComputerName` と `scutil --get LocalHostName` を使い、利用可能な値から提案する。どちらも取得不能・空値の場合は今回の Mac の識別名を本人に尋ねる。名前は登録時の識別子であり、後日 Mac 名が変わっても既存 Runner を自動改名・再登録しない。リポジトリ候補は現在の作業先とセッションに結び付いた remote から確認する。

本人が接続確認のみを明示的に希望した場合は、起動前に既存 workflow と待機ジョブの要求 labels を調べる。既定 labels だけを要求する job は追加した専用ラベルに関係なく配送され得る。適合する待機ジョブや不明な配送条件があれば、起動を保留して担当者と調整する。調査後の新投入までは防げないことも伝え、無断の workflow 変更やジョブ取消で解消しない。

実行中・待機中の workflow と各 jobs は全ページ確認する。active run に jobs がまだ存在しない、必要な labels を取得できない等の場合は「配送なし」とせず未確認として起動を保留する。調査後に時間が空いた場合は登録・起動の直前に再確認する。

回答後、CI 短名・host/repository・新規/共用・Runner 名/labels と本人の指定または委任の根拠を会話か構築記録へ残す。CI 短名・リポジトリへの包括的な選定委任しかない場合も、具体値を提示して本人の回答を待つ。UID、home/root/cache/service、対応 architecture・配布物の版は確認した環境から導出して提示し、逐一質問しない。本人が選んだ値の衝突・不適合や後から見つかった必要情報は、代替案とまとめて追加確認できる。既知の質問を小出しにしない。

### 確認後の環境照合

管理者ユーザーで macOS・機種・ネイティブ architecture・現在の権限と GitHub 認証を確認する。Rosetta のプロセス architecture とハードウェアを区別する。`gh auth status --hostname HOST` が sandbox 内で失敗した場合は、許可された昇格読取で再確認してから認証不良と判定する。管理者認証は管理者側に保持する。

ヘルパー実行用の `PYTHON` は管理者ユーザーが利用できる Python 3.9 以降の実体の絶対パス、`SCRIPTS` はインストール済みのこのスキルの `scripts` ディレクトリの絶対パスとする。Python の候補で `-I -B -c 'import os,sys; print(os.path.realpath(sys.executable)); print(sys.version_info[:3])'` を実行して実体と版を読み、実体を直接起動できることを確認する。後で root で実行する場合は、実体・スクリプト・それぞれの親パスまで信頼できることを別途確認する。

`"$PYTHON" "$SCRIPTS/inspect_host.py"` でホストを読み取る。既存アカウント候補を調べる場合は `--ci-user "$ci_user"` を添える。`ci_user` は確認対象の短名。必要に応じて `sysctl -n hw.optional.arm64`、`id`、`dscl` の必要属性だけを補う。

本人確認済みの入力を基に、以下を会話または構築記録へ確定する。パスや version はその Mac で決め、秘密は含めない。

| 項目 | 決め方 |
| --- | --- |
| 管理者、Mac の識別 | 現ユーザーの admin 所属・対象 Mac を確認。共有用記録に serial number は不要 |
| CI 短名・表示名・UID・home | 既存の CI 標準ユーザーを基本候補。`dscl` の home を確認し、同名だけで再利用しない |
| GitHub host、owner/repo、URL | 本人確認済みの host/owner/repo を remote / API と照合。HTTPS の認証済み GitHub または GHES。GHES の対応版・API・Runner 配布元はそのサーバーで確認 |
| Runner 名・custom labels | repository 内で衝突しない名前。複数 Mac では host 区別も含める。既定の OS/arch labels を維持し routing を確認 |
| 配置・service label | repository と Runner ごとに一意。home 下の専用 root、`_work`、ログ、一時領域を分離する |
| tool cache・bin | 新設時は CI home 内。既存の安全な CI 専用 cache は所有権・LaunchAgent/workflow の整合を確認して保持 |
| Xcode・runtime・必要ツール | 対象 workflow の要件と実際の導入済み環境を照合。Xcode path は `DEVELOPER_DIR` で明示し、Mac 共通の選択を無断変更しない |
| 保護対象 home | 管理者・個人ユーザーの対象を検出・確認。CI 自身や全 `/Users` を対象にしない |
| 設定と証拠 | 項目・scope（Mac 全体 / AC / CI UID）・現在値・採用値・根拠・復元値。未観測値は unknown |

短名や service 名は英数字・`-_.` 等の限定した文字集合に絞り、先頭 `-`・空文字・改行・制御文字を拒否する。home/root/cache は絶対パスで `..` を許可しない。shell へ文字列を連結せず、引数で渡す。

## 2. 登録前の信頼境界と既存構成

- repository の公開範囲・権限・実行経路を読み取り、どの主体のコードが実行されるか調べる。private 表示だけで信頼済みと判断せず、包括的な信頼確認を本人へ求めない。外部コードの実行経路や、異なる信頼範囲の Runner を同一 CI ユーザーで共用するなどの具体的な懸念が見つかった場合だけ、対象・影響・対応案を示して判断に必要な運用事実を尋ねる。同一 UID の別 Runner へアクセス可能なことを説明し、信頼が異なる場合は別 UID を候補にする。別 UID も VM と同等の隔離ではない。
- 管理者 API で repository visibility、Actions 権限、fork workflow / write token / secrets の送付設定を確認する。GitHub.com なら `GET repos/OWNER/REPO`、`GET repos/OWNER/REPO/actions/permissions/fork-pr-workflows-private-repos` を使える。token 発行・登録の直前にも再取得し、準備中に変更されていないことを確かめる。API がその契約/ホストで提供されない場合は設定画面や該当公式資料で確認し、不明を「無効」と見なさない。信頼できない外部コードが実行され得る状態は登録・起動を保留し、無断で repository 設定を変更しない。
- workflow の外部 PR、`pull_request_target`、外部 ref / artifact を実行する経路も必要範囲で読む。登録直後に既存の待機ジョブが配送され得るので、routing labels と実行中・待機中ジョブを先に確認し、具体的な競合があれば担当者と調整する。スキルから自動 dispatch はしない。
- 既存 CI ユーザーは非 admin、通常のローカル UID、期待した home・owner・mode・shell を確認する。home と書込先の全既存 path component の symlink を拒否する。home は通常 700。既存権限が違えば勝手に全域 chmod せず用途を確認する。
- 再利用ユーザーの用途と個人・管理者の資格情報の有無を、担当者確認やファイル/設定の存在・アクセス可否で必要範囲だけ調べる。`.credentials` 等の Runner 自身の正常な登録情報は想定内。SSH/gh/Keychain/Apple Account 等の内容を取得しない。個人認証のあるユーザーは無断削除・sign out せず、別 CI ユーザーを選ぶ。
- 管理者側から CI UID に降格して、保護対象 home と認証領域の read/search 拒否を `test -r` / `test -x` で確認する。中身を開いて試さない。必要なら CI ユーザーだけの deny ACL を追加し、変更した ACE と元の ACL を記録する。root での read 判定は代替にならない。共有用途や既存 ACL と衝突する場合は止める。

root で動かす script / staging は CI UID が変更できない信頼領域に置く。所有者・mode・symlink・親パスも確認し、レビューした script と配布物の hash を固定して実行直前に再照合する。ユーザー指定 config を root で `source` / `eval` しない。root は CI 所有 tree を経由して script を実行・書込しない。

信頼経路では POSIX mode だけでなく ACL の書込許可も確認する。macOS の ACL 表示は名前でなく UUID の場合がある。管理者側の Homebrew ツールには admin グループ書込可能な親があり得るため、staging と同じ条件で一律拒否・chmod しない。実体と全親の所有者・ACL・書込可能な主体を確認し、管理者だけが変更でき、CI がその管理者グループに属さないことを確かめる。CI の PATH に管理者の Homebrew を追加する許可とは分ける。

## 3. OS ユーザー準備とツール配置

### 実行環境と認証

構築処理は管理者側のローカル Terminal で行う。必要な管理者認証は `sudo`、新 CI パスワードは `sysadminctl -password -` 等のその OS の非表示プロンプトへ入力する。パスワードをコマンド引数・チャット・ファイル・ログへ保存しない。画面操作が必要なら OS の標準画面へ案内する。CI ユーザーの通常作業は不要。

Terminal を開く直前のチャット案内は「Terminal が自動で開きます。開いたら、画面の案内に沿って操作してください。」に留める。生成する構築スクリプトは Terminal が開くと処理を始め、追加の Return 待ちは設けない。スクリプトは認証を呼ぶ直前に、その操作が必要な理由を Terminal に表示する。新規ユーザー作成時は、macOS のシステム管理アクセスの許可ダイアログも作成コマンドの直前に案内する。既存ユーザーへの追加では、最初に CI UID でコマンドを実行する前に管理者認証の理由を表示する。

以下は、値を確定し検査した後に組み立てる構築 script の基本形。`ci_user` / `ci_home` は読み取った実値であり、下記が未設定なら実行を拒否する。sudo 認証は token 発行より前に済ませる。root 入口と CI 降格前に `cd /` し、管理者の private staging cwd を CI に継承しない。

```bash
set -euo pipefail
set +x
: "${ci_user:?}" "${ci_home:?}"
cd /
as_ci() {
  /usr/bin/sudo -H -u "$ci_user" /usr/bin/env -i \
    HOME="$ci_home" USER="$ci_user" LOGNAME="$ci_user" \
    PATH="$ci_home/bin:/usr/bin:/bin:/usr/sbin:/sbin" "$@"
}
```

`as_ci` は管理者から非 root の CI UID へ実行する。追加の値は argv で渡し、複雑な処理は `as_ci /bin/bash -s -- ARG... < TRUSTED_SCRIPT` のように管理者が開いた stdin で渡す。CI から読めない staging path を降格先へそのまま渡さない。環境を丸ごと移さず、必要な HOME/USER/LOGNAME/PATH と明示した値だけにする。

Python で CI 側の処理を実行する場合、macOS の `/usr/bin/python3` ランチャーは `env -i` 後にも Xcode の環境変数を追加し得る。実行先で `sys.executable` の実体・所有権・実行可否を確認して直接起動し、最初に書込みのない UID・cwd・環境・配置先の検査を行う。OS が追加する `__CF_USER_TEXT_ENCODING` を除外する場合は、そのキーだけを明示的に除いて残りの許可値を照合する。未知の環境変数をまとめて許可しない。

### 新規ユーザーの場合

1. 短名の不存在、候補 home の不存在、同名 directory service account の不存在を確認する。UID を固定しない。
2. OS の `sysadminctl` の使用法を確認し、下記の案内を出して標準ユーザーを作る。`-admin` は付けない。home の初期化は `createhomedir -c -u "$ci_user"` 等の OS 標準手段を使い、CI 所有と 700 を確認する。既存なら新規作成はせず検査・再開へ進む。
3. `id`、`dscl` の home、admin 非所属、home の owner/mode/link を再確認する。`sysadminctl` の終了コードだけで成功としない。作成と検証が成功してから CI 領域への配置と Runner 登録へ進む。CI 領域への通常の配置は以後 CI UID で行う。
4. 個人 home の境界を CI UID から確認する。必要な ACE の例は `sudo chmod +a "user:$ci_user deny list,search,readattr,readextattr,readsecurity" "$personal_home"`。既存の有効な拒否があれば重複追加しない。構築で追加した ACE だけを復元対象にし、ACL 全体を消さない。

新規ユーザー作成時の Terminal 表示例。構築スクリプトでは、それぞれのコマンドの直前に表示する。

```bash
printf '%s\n' "標準ユーザー $ci_user の作成に管理者権限が必要です。" \
  '求められたら、現在の Mac 管理者のパスワードを入力してください。入力は非表示です。'
/usr/bin/sudo -v

printf '%s\n' "$ci_user のログイン用パスワードを設定してください。入力は非表示です。" \
  'macOS が「Terminal がこのコンピュータを管理しようとしています」と表示したら、' \
  'ユーザー作成に必要な許可なので［許可］または［OK］を選んでください。'
/usr/bin/sudo /usr/sbin/sysadminctl -addUser "$ci_user" -fullName "$ci_display" \
  -home "$ci_home" -shell /bin/zsh -password -
```

### 既存ユーザーの場合

前節の安全条件と既存の配置を確認する。パスワード再設定、home の全域変更、既存 Runner の再登録、共通ツールの置換をしない。共用ユーザー内に別 repository の専用 root / service / logs を作る。

保護対象 home へのアクセス可否の確認など、最初の `as_ci` より前に、Terminal で認証の理由を表示してから `sudo -v` を実行する。

```bash
printf '%s\n' "既存の CI ユーザー $ci_user の権限でアクセスと配置先を確認するため、管理者認証を行います。" \
  '求められたら、現在の Mac 管理者のパスワードを入力してください。入力は非表示です。'
/usr/bin/sudo -v
```

### 必要ツール

- Xcode の実在・版・license / first launch・必要 runtime と device type を管理者から確認する。`DEVELOPER_DIR=... xcodebuild -version` と `xcrun simctl list runtimes -j` 等を使う。不足は管理者側の導入を案内し、CI に admin / Apple Account を渡さない。CI ユーザーで初回 GUI 権限が必要な場合だけ案内する。
- Runner は対象 repository の `GET repos/OWNER/REPO/actions/runners/downloads` またはサーバーの登録画面から対応 OS/architecture を選ぶ。GitHub 公式 `actions/runner` release またはその GHES の公式配布先と対応表で source/version/arch/digest を確認する。downloads API に digest が無ければ release の公式 checksum を別に取得する。
- Git LFS は必要な repository でのみ導入する。導入済みバイナリの実行可否・版・信頼できる配置を CI UID から確認し、足りなければ公式 `git-lfs/git-lfs` release の macOS 配布物と checksum を照合する。管理者の個人 Homebrew や認証を PATH 経由で継承しない。
- Python/uv/その他は対象 workflow の必要分だけ、CI user 領域へ導入できる公式手段を選ぶ。workflow が job 内で管理するものを重複導入しない。sudo を要求する job 用 installer の失敗を CI admin 化で解消しない。
- tool 配置と hash 検証は CI UID で行う。既存 bin が異なる場合は上書きせず影響を確認する。新規の bin、runner parent、cache は CI 所有・通常 700 とし、作業 file の umask は 077。ダウンロードを `curl | sh` で root 実行しない。

umask 077 下で実行ファイルを 755 として作る場合、作成時の mode 指定だけでは 700 になる。CI UID で作成したファイルの所有権・symlink を確認し、開いた file descriptor に `fchmod` するなどして必要な実行 mode を明示し、再取得する。

作業中の配布物・script・ログは、作業先の指示に沿った一意な private directory にまとめる。Git checkout 内に作る場合は Git の除外を確認する。永続 Runner を checkout/worktree や自動消去される一時領域に置かない。

## 4. リポジトリ専用 Runner の登録

1. remote Runner 一覧を全ページ読み、同名と想定 ID の既存状態を調べる。配置先、LaunchAgent、`.runner`、`.service` が既存なら登録を始めず「診断・再開」へ。同じ名前を `--replace` で置換しない。
2. verified archive の member 名に含まれる絶対パス・`..`・想定外リンクを拒否する。一方、公式 Node 同梱物には `../lib/...` を指す相対 symlink があるため、リンク先の `..` や symlink の mode 777 を一律に拒否しない。リンク元からの正規化とリンクの連鎖を含む解決先が専用 root 内に収まり、確認済み配布物の内容と一致することを検査する。通常の file/directory の不要な書込権限は別に検査する。専用 root を CI UID で新規作成し、CI UID で展開する。root 所有の場所で解凍して CI tree へ再帰 chown する方式は使わない。
3. 管理者側で `sudo -v` を済ませ、次の最小経路で短期 token を非記録で登録処理へ送る。`HOST` / `OWNER/REPO` / URL / Runner name / labels / root は検査済み実値を argv で渡す。`gh` の path は管理者側で確認する。`set -x`、token を含む `tee`、環境 dump を禁止する。

```bash
# 管理者側の構築 script。as_ci は前節で定義。
set -o pipefail
set +x
unset GH_DEBUG
: "${github_host:?}" "${repository:?}" "${runner_root:?}"
: "${repository_url:?}" "${runner_name:?}" "${runner_labels:?}"
printf '%s\n' 'CI ユーザーの権限で Runner を登録するため、管理者認証を確認します。' \
  '求められたら、現在の Mac 管理者のパスワードを入力してください。入力は非表示です。'
/usr/bin/sudo -v
gh api --hostname "$github_host" --method POST \
  "repos/$repository/actions/runners/registration-token" --jq .token |
  as_ci /bin/bash -c '
    set -euo pipefail
    set +x
    root=$1; url=$2; name=$3; labels=$4
    IFS= read -r registration_token
    [[ -n "$registration_token" && "$registration_token" != null ]]
    export ACTIONS_RUNNER_INPUT_TOKEN="$registration_token"
    unset registration_token
    trap "unset ACTIONS_RUNNER_INPUT_TOKEN" EXIT
    cd "$root"
    ./config.sh --unattended --url "$url" --name "$name" \
      --labels "$labels" --work _work
  ' runner-register "$runner_root" "$repository_url" "$runner_name" "$runner_labels"
```

短期 token はプロセスのメモリと pipe だけを通し、管理者の長期 token は CI へ渡さない。同じ CI UID のプロセス間を秘密の隔離境界とは扱わない。公式 runner の当該版が `ACTIONS_RUNNER_INPUT_TOKEN` を扱うことをソース/ヘルプで確認する。通常の自動更新を止める `--disableupdate` は付けない。

pipe を使えず token file が必要な場合だけ、管理者 private 領域へ mode 600・排他的作成し、成功・失敗・INT/TERM の全終了経路で対象 file を削除する。強制終了で残る可能性は記録し、再開前に当該残存 file を削除する。新しい token を発行して再開し、file 削除を GitHub 側 revoke と称さない。

4. CI UID で `.runner` の `agentId` / `agentName` / `gitHubUrl` だけを抽出する。UTF-8 BOM を含み得るため、Python では `utf-8-sig` で読み、JSON object・ID・name・URL の型と期待値を検証する。`.runner` 全文や `.credentials*` は取得・表示しない。管理者 API の該当 ID と repository/name を照合し、host・repo・Runner ID・name を非秘密の構築記録に保存する。名前だけで最終受入しない。登録後に失敗した場合もこの ID を回収してから再開する。JSON の読取失敗を未登録と扱って token 発行や config を繰り返さない。
5. 同時に他 Runner を作業している担当者がいないか確認し、共有ツール更新は避ける。root/_work/ログ/ジョブの temp・DerivedData・Simulator UDID は分ける。別 repository の concurrency 設定を Mac 全体の排他とは扱わない。

## 5. GUI ログイン時の自動起動

CI の `~/Library/LaunchAgents` に repository / Runner 専用 plist を配置する。LaunchDaemon で GUI session を代用しない。service label は同じ CI UID 内で一意にし、runner が自動生成する `.service` と plist path を一致させる。カスタム service の起動入口は `runsvc.sh`。

- 当該配布物の `bin/actions.runner.plist.template` / `svc.sh` / `bin/runsvc.sh` を確認する。`bin/runsvc.sh` を専用 root の `runsvc.sh` へ CI UID で配置し、実行可能にする。
- helper を管理者側で実行し、一意な staging に生成結果を保存する。`runner_label` と `tool_cache` は「確認後の環境照合」で決めた service label と cache の絶対パス。`plutil -lint` と `plistlib` で内容を確認する。

  ```bash
  "$PYTHON" "$SCRIPTS/render_launchagent.py" --user "$ci_user" --home "$ci_home" \
    --runner-root "$runner_root" --service "$runner_label" --tool-cache "$tool_cache"
  ```

- helper は新規の home 内 root/cache 用。既存の home 外 cache は、CI 専用・owner/mode/親パス・workflow 整合を検査した場合だけ、公式テンプレートを `plistlib` で展開する別経路で保持できる。helper の入力検証を緩めたり、他 UID から同じ 700 cache を共有したりしない。
- HOME/USER/LOGNAME、許可した PATH、`AGENT_TOOLSDIRECTORY`、必要な `DEVELOPER_DIR` 等だけを明示する。Python/uv/tool cache の workflow 設定と整合させる。管理者の環境全体や個人 PATH はコピーしない。Runner は登録時の `env.sh` で PATH を `.path` に保存し、`runsvc.sh` が起動時にその値で plist の PATH を上書きする。したがって登録前に承認済み CI PATH を確定し、登録時環境・生成 plist・`.path` を一致させる。追加の tool bin が必要なら3箇所を整合させ、plist の変更だけで有効になったと判断しない。helper の標準 PATH は CI の `bin` と OS 標準パスに限定される。
- CI UID で既存 Library/LaunchAgents/Logs と親 path の owner・symlink を検査し、必要なディレクトリだけ作成する。標準の Library 全域を chmod しない。専用 root/cache/log directory は他 UID への公開を避ける。
- 管理者が開いた生成 plist の stdin を CI UID に渡し、`open(..., "xb")` または noclobber で plist を作る。`.service` も CI UID で排他的作成する。既存 file があれば上書きせず、内容一致と作業記録を確認して再開する。
- 最終 plist の owner・mode・label・`runsvc.sh`・WorkingDirectory・log path を再読確認する。`KeepAlive` や launchd environment の export を無条件に追加しない。

CI ユーザーに GUI ログインすると LaunchAgent が起動する。すでに CI の GUI session がある場合は、本人の `gui/UID` domain 内で `launchctl bootstrap gui/UID PLIST`（未登録時）を管理者側から適切な `launchctl asuser` と CI UID 実行で行えるか確認する。`asuser` は UID 降格ではないため両者を混同しない。権限や session が不足する場合は初回 GUI 操作の際に読み込む。既存 CI ユーザーを追加登録のためにログアウトさせず、他 Runner の service を停止しない。

GUI ログイン前でも CI UID の OS 補助プロセスは起動し得るため、「その UID のプロセスが0件」を構築の必須条件にしない。`launchctl` の権限エラーや操作非対応も GUI 不在の証拠ではない。対象 UID、実行権限、GUI domain の必要な情報、本人のログイン操作を対応付け、不明なら起動前確認を保留する。確認のために補助プロセスを停止しない。

復旧補助の設置も依頼されている場合は、[独立した補助 LaunchAgent の追加](recovery-service.md) へ進む。既存 Runner への補助追加だけなら、この手順のユーザー作成・登録・電源設定を再実行しない。

## 6. 電源・CI ユーザー設定

まず `pmset -g custom` / `pmset -g cap` で機種と電源別の現値を保存する。AC 接続時の本体 idle sleep を防ぐため、対応する Mac では `sudo pmset -c sleep 0` を採用する。`-a` で battery まで広げない。設定後は値を再読し、必要なら OS の Battery / Energy 設定で「ディスプレイがオフのときに自動スリープさせない（電源アダプタ使用時）」の実効設定も確認する。OS/MDM/機種差で適用不可なら成功とせず理由を残す。

AC 電源設定は全ユーザーに効く。本体 idle sleep の変更では display / disk sleep の現在値を維持する。disk sleep は実ストレージやジョブに固有の要件があるときだけ検討する。蓋閉じ・手動スリープ・停電・通信断まで防げる設定とは報告しない。

ユーザー設定は CI UID と対象 GUI の security/audit session を照合して読む。既存ユーザーは password 要求の現在値、新規ユーザーは OS の初期値を維持する。確認方法は [CI の password 要求設定の読み取り](session-settings.md) に従う。screensaver の必要キーや App Nap の設定はジョブの要件に応じて確認し、キーの不存在、読取拒否、実動作の未観測を区別する。通常構築での password 要求は読み取り・記録の対象とし、ロック条件の比較は GUI テストの具体的な不具合を調べる場合に扱う。

Xcode/Simulator のジョブを使う場合、`DevToolsSecurity -status`、CI の `_developer` 所属、必要な GUI/TCC 権限を確認する。Developer mode は Mac 全体、group/TCC は対象ユーザーなど scope を分ける。不足している必要権限だけ、OS/Xcode の公式手順と対象ジョブに従って管理者から設定する。`DevToolsSecurity -enable` や `_developer` 追加は必要性を確認してから行い、Automation Mode / Accessibility / Screen Recording 等をまとめて許可しない。TCC の DB を直接編集しない。人の GUI 許可が必要なら対象アプリと操作を具体的に案内する。

復元は記録した「自分が変更した項目」だけ。pmset の全 default 復元、ACL 全削除、ユーザー設定の一括消去はしない。設定の変更前後と復元コマンドは、秘密を含めず構築記録へ残す。FileVault / 自動ログイン / 個人のロック設定は変更しない。

## 7. 人の初回操作と構築完了

未実施の操作は「戻れましたか」という完了確認でなく、「戻ってください」と依頼し、完了後の連絡とこちらで行う確認を伝える。案内例のユーザー名は、今回の CI ユーザーの表示名または短名と、元の管理者ユーザー名に置き換える。

> 「{CI ユーザー名}」ユーザーにログインしてください。初回ログイン時は macOS の初期設定が表示されるため、画面に沿って進めてください。Apple Account へのサインインは不要です。求められた場合はスキップしてください。
>
> デスクトップが表示されたら、ログアウトせずに、ユーザー切替で「{元の管理者ユーザー名}」に戻ってください。
>
> 戻ったら、このチャットで「戻りました」と教えてください。こちらで Runner の接続状態を確認します。

既存 CI ユーザーがすでに GUI ログインしている場合は、初回ログインと初期設定の依頼を省き、必要な操作だけ案内する。

1. CI ユーザーへ初回 GUI ログインしてデスクトップ準備と必要な権限設定を行ってもらう。Apple Account サインインや日常の開発・手動 setup は要求しない。
2. CI をログアウトせず、高速ユーザー切替で元の管理者ユーザーへ戻ってもらう。ログアウトと切替を区別する。既存 CI session を再利用する場合も、その session が維持されていることを確認する。
3. 元の Codex チャット・管理者認証から次を実行する。CI session に管理者の `gh` 認証を持ち込まない。

```sh
"$PYTHON" "$SCRIPTS/check_runner.py" \
  --host "$github_host" --repo "$repository" --runner-id "$runner_id" \
  --expected-name "$runner_name" --expected-label "$expected_label"
```

`github_host` と `repository` は本人が確認した GitHub host と `owner/repo`、`runner_id` と `runner_name` は登録後に `.runner` と API で照合した ID と名前、`expected_label` は配信条件から決めた期待ラベル。期待ラベルが複数なら `--expected-label` を繰り返す。期待ラベルを指定する必要がなければ引数を省略する。Runner ID は同じ repository/host と組で照合する。

OS 名を自前で検証する場合も、GitHub API の `macOS` と `osx` を大文字小文字を区別せず扱う。`scripts/check_runner.py` は両方に対応しているので、`osx` 固定の判定を別に作らない。

4. exact ID/name/OS/labels が一致し、API が `status=online`、`busy=false` を返した観測時刻を保存する。このスナップショットで構築完了とし、将来も常時 online の保証にはしない。`busy=true` は job 実行中なので再登録せず、担当者と調整して idle を待つ。待ち時間を理由にジョブを中断しない。
5. 完了報告には Mac・CI user・repo・Runner ID/name・配置・LaunchAgent・設定差分・online/idle の時刻と根拠・初回操作・再起動後の手順・未確認事項を簡潔に記す。ジョブ/GUI テスト成功や背景 CI session の実ロックを推定しない。代表ジョブ・GUI テストは求められた場合だけ別の動作確認として実施する。

再起動後は人が通常認証で FileVault のディスクロックを解除し、CI ユーザーに GUI ログインする。Runner はそのログイン時に自動起動する。CI はログアウトせず管理者へ高速ユーザー切替する。Mac 停止・CI logout 中は Runner が offline になり得る。

## 8. offline 診断と安全な再開

環境を直す前に、今回の record と exact ID を使い次の段階を切り分ける。

| 状態 | 対応 |
| --- | --- |
| API 認証/権限/通信/404 | 正しい host/repo/ID と管理者 auth を確認。不明を offline と断定しない。token を再発行して Runner を登録し直す理由にはならない |
| 登録前で user/root だけ存在 | user と所有権を再検査。root の `.runner` / `.credentials*` の存在、remote の名前/ID を確認し、未登録か確定する。既存展開を上書きしない |
| remote 登録済み・LaunchAgent 未作成 | local `.runner` の ID/name/URL と remote を照合し、同じ登録を使って不足した service 準備だけ進める |
| plist と `.service` の片方だけ存在 | 対象/owner/内容が今回の record と一致したら不足側だけ排他的作成。異なる場合は停止 |
| online / busy | Runner は接続している。idle 待ちを担当者と調整。サービス停止・再登録・ジョブ取消はしない |
| offline・CI logout / 再起動後 | 人が CI へ GUI ログイン。FileVault は維持し自動ログインを追加しない |
| offline・GUI login 済み | CI UID の `gui/UID/LABEL` を確認。service 名/runner-root/runsvc 実行可否/owner/plist/env の必要項目/ネットワークを検査し、未登録serviceの起動等、当該構築の不足だけを補う |
| 登録情報が矛盾・別 Runner と衝突 | `--replace`、config 再実行、削除で解消せず停止して記録と現況を報告。移設や更新障害復旧など対象外の作業に拡大しない |

実行結果には失敗した工程・固定した原因分類・終了コードと、その時点で確定した非秘密の identity を残す。秘密を含む stdout/stderr 全文を抑止しても、工程名まで失わないようにする。情報不足なら、同じ操作を再実行する前に、属性・環境のキー名や許可値との一致・指定された登録情報だけを読む診断へ分ける。人の「完了」連絡だけで次工程へ進まず、保存結果と必要な API を照合する。失敗時の記録は次回結果で消さない。

準備途中の再開は、今回の作成記録・UID・home が一致し、未登録であることを照合して行う。書込み前の読み取り専用検査で UID・cwd・許可した環境値・既存パスの安全性と root 不存在を再確認できた場合だけ、不足した準備を再開する。既存 root の途中展開・登録有無が不明な場合は上書きしない。config を開始した記録があれば、ローカル ID が読めなくても remote の登録状況を確認し、読み取りの復旧を優先して token 発行・config を繰り返さない。

`launchctl print` 全文は env を含み得るため保存・表示しない。state/pid/program/domain 等の必要行だけ抽出する。Runner `_diag` やログも secret/個人情報が混じり得るので対象・期間を絞り、共有前に確認する。`.credentials*` の内容は診断でも読まない。前面 console と `IOConsoleLocked` は背景 CI の実ロック状態を証明しない。

再開では local/remote の到達段階を最初に照合する。CI UID で `.path` の単一 PATH 値と承認済み bin の一致・owner・link を検査する。`.env` は環境全体を表示せず、当該版の `env.sh` が保存する変数の名前と必要な非秘密値だけを確認する。不明な値・認証・個人パスがあれば script として source せず停止する。既存の他 Runner の `.path` / `.env` を書き換えない。token 発行の失敗なら新しい token を発行できるが、config 成功後の通信失敗は重複登録の恐れがあるため、remote 一覧と local ID を先に確認する。途中失敗の root を保全する必要がある場合は、未登録・未稼働を確認した当該 directory だけを一意な別名へ移し、記録してから新規 root を作る。登録済み Runner を一律に移動・消去しない。

## 公式根拠と実行時の再確認

取得版や OS によって仕様が変わるため、実行時は対応する版を確認する。

- [GitHub: macOS service 構成](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/configure-the-application?platform=mac)
- [GitHub: Runner API（取得・登録 token・ID による GET）](https://docs.github.com/en/rest/actions/self-hosted-runners)
- [GitHub: self-hosted runner の信頼境界](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners)
- [公式 Runner source](https://github.com/actions/runner): `src/Runner.Listener/CommandSettings.cs` の環境入力、`src/Misc/layoutbin/actions.runner.plist.template` と `darwin.svc.sh.template`、`src/Misc/layoutroot/env.sh`、`src/Misc/layoutbin/runsvc.sh`。実行時の取得版に対応する source を参照。
- [Git LFS 公式配布](https://github.com/git-lfs/git-lfs/releases)
- [Apple: sleep / wake 設定](https://support.apple.com/guide/mac-help/mchle41a6ccd/mac)
- 実行先の `man pmset`、`man launchctl`、`sysadminctl` の usage。`pmset -c` は AC のみ、`sleep 0` は idle system sleep を無効化する。ディスプレイ・disk・画面ロックとは区別する。
