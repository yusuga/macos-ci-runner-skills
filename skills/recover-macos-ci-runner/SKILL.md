---
name: recover-macos-ci-runner
description: macOS の既存 GitHub self-hosted runner の GUI 未ログイン、LaunchAgent 未ロード、登録消失、offline、再接続競合、残留 Worker、CI 停滞を診断し、依頼範囲の対象だけ復旧して最新 PR head の CI 開始を確認する。新規構築・移設・登録解除・OS ユーザー削除には使わない。
---

# macOS CI Runner 復旧

既存 Runner の GitHub 側と CI GUI session 側を照合し、正常ジョブを保護しながら必要な対象だけ復旧する。まず [復旧手順](references/recovery.md) を読み、対象・承認範囲・観測時刻を揃える。

- `$recover-macos-ci-runner` 単独の呼び出しは既存 Runner の復旧依頼として扱う。診断だけの指定を優先する。対象候補は現在のリポジトリ、設置記録、既存 helper の固定設定から絞り、不明・複数なら必要な識別情報だけ確認する。PR の指定がなくても復旧できる。PR 関連の照合は対象 PR がある場合に行い、特定できなければ Runner の復帰と CI 開始未確認を分ける。
- [復旧の順序](references/recovery.md#復旧の順序) に従い、CI ユーザーが未ログインなら本人に GUI ログインを促す。既存の正常な LaunchAgent が未ロードならこのスキルで読み込む。ログイン・再登録・読込・再起動の各段階で再診断し、複合障害を一つずつ解消する。成否不明の操作は再送しない。
- GitHub の登録が見つからない場合は [再登録手順](references/reregister.md) を読み、このスキル内で消失判定、必要な承認・認証、再登録、新 ID での復帰確認まで進める。通常の再起動や別スキルへの切替を挟まない。
- host/owner/repo、Runner ID・名前・labels、CI UID、GUI domain、対象 LaunchAgent label、PR 番号を既存の記録と現在値から特定する。具体値が既に依頼・了承されていれば再確認しない。対象が曖昧な間は読取まで進める。
- 診断を先に行う。helper の認証成功は、再起動や run キャンセルへのユーザー承認を意味しない。必要性が確認でき、依頼で認められた対象だけ再起動する。正常ジョブ、観測不足、GitHub の待機条件を再起動で解消しようとしない。
- 古い run を止める必要がある場合は run ID、最新 head との関係、止める理由を具体化する。その ID のキャンセルが既に承認されていなければ本人の確認を待つ。再実行・workflow dispatch も既存承認を確かめる。
- 受付 helper が設置済みなら、`scripts/recovery_client.py` で `status` / `logs` を読み、条件成立後の `restart` は一度だけ送る。設置されていなければ、既存の管理者認証によるローカル `osascript` / `sudo` 手順へ進む。復旧依頼だけで新しい特権構成を設置しない。秘密情報はチャットへ受け取らない。
- helper は CI UID で動き、固定対象だけを扱う。管理者の GitHub 認証を CI へ渡さない。同じ CI UID のジョブと helper は同じ信頼境界にある。helper 未接続・権限不足・API エラーを offline と断定しない。
- 再接続競合は最大 5 分、15–30 秒間隔で観測する。再起動の timeout・応答消失は成否不明として status と GitHub を再観測し、自動再送しない。期限内に解消しなければ残条件を報告する。
- PR head は開始時・変更操作直前・最終確認時に再取得する。更新されていれば旧 head の観測で完了せず、最新 head に対象を更新する。PR head SHA、テスト用 merge SHA、実際の checkout SHA を区別する。

完了報告では **Runner online 復帰**、**対象 Runner への割当・ジョブ開始**、**テスト対象を選ぶ選択ジョブの成功**、**テスト本体開始**、**全 CI 成功** を別々に判定する。依頼が CI 開始確認までなら、最新 head との対応と対象 Runner の job 開始を確認して完了できる。ジョブが始まっただけでテスト開始・全 CI 成功とは報告しない。

## 付属 client

Python 3.9 以降の標準ライブラリのみを使う。root で実行しない。[復旧手順](references/recovery.md) で確認した Python 実体、client スクリプト、UNIX socket の絶対パスと期待 CI UID を指定する。client は接続後の `getpeereid` で server UID を照合し、固定 `{op}` だけを送る。

- `scripts/recovery_client.py`：明示された操作を一回だけ送信する。自動再起動・キャンセル・再送・管理者認証を行わない。
- `tests/test_client.py`：実 UNIX socket による peer UID 照合・通信上限・timeout・不正応答等のローカル試験。実 Runner と GitHub を操作しない。

通常ユーザーの macOS で `"$PYTHON" -B -m unittest discover -s "$SKILL_DIR/tests" -p 'test_*.py'` を実行する。名前付き UNIX socket の試験にはその作成が許された環境と、短い絶対パスの書込可能な一時ディレクトリが必要。通常はシステムの一時ディレクトリを使う。場所を指定する場合はコマンド単位の `TMPDIR` で渡し、socket のファイル名を含めて 103 バイト以下になるようにする。
