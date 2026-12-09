# 動きのタグリスト（試案）

判定方法: R = ルールで自動判定 / S = 見本から類似検索で候補付け

## 1. 構造（全体の性質）
- loop（ループ）/ oneshot（単発） … R: 先頭と末尾の姿勢・速度の一致（0.13.0 で自動タグ「ループ」「単発」として実装。docs/motion_search.md）
- inplace（その場）/ root_motion（移動あり） … R: ルートの移動量
- cyclic（周期あり）＋周期数 … R: 周期スコア
- transition（つなぎ）… R: 開始と終了の姿勢が大きく違う

## 2. 移動
- idle（待機）… R: 動きの量が小さい
- walk / run / sprint … R: ルート速度と接地リズム
- strafe（横移動）/ backward（後退）… R: 移動方向と体の向き
- turn_L / turn_R ＋角度 … R: 旋回量
- jump / fall / land … R: 全足の接地なし、重心の上下
- crouch_move（しゃがみ移動）… R: 重心の高さ
- fly / hover / glide（飛行系）… R: 接地なし＋翼の周期

## 3. 攻撃
- punch（パンチ）… S: 手先の軌跡と体幹の回転
  - jab（ジャブ）: 前の手で短く速くまっすぐ
  - seiken / straight（正拳突き・ストレート）: 後ろの手でまっすぐ、腰の回転を伴う
  - hook（フック）: 横から弧を描いて入る
  - uppercut（アッパー）: 下から上へ突き上げる
  - backfist（裏拳）: 肘を軸に外側へ振る
  - hammer（鉄槌）: 上から振り下ろす
- kick（蹴り）… S: 足先の軌跡、腰と軸足の回転
  - front（前蹴り）: 正面へまっすぐ伸びて戻る
  - roundhouse（回し蹴り）: 横から弧を描いて入る
  - side（横蹴り）: 体を横に向けて足裏を突き出す
  - back（後ろ蹴り）: 後方へ伸ばす
  - axe（かかと落とし）: 高く上げてから真下へ振り下ろす
  - spinning（回転蹴り・後ろ回し蹴り）: 体が一回転してから蹴る。体幹の回転量で判定
  - knee（膝蹴り）: 膝が先端として前上方へ出る
  - low（下段蹴り）: 足先の高さが低い
- slash（斬り）… S: 手先（武器先端）の軌跡。方向は体の向き基準で判定
  - kesa（袈裟斬り）: 肩の上から斜め下へ
  - gyaku_kesa（逆袈裟斬り）: 斜め下から肩の上へ
  - kiriage（斬り上げ）: 下から真上へ
  - karatake（唐竹・真上から振り下ろし）: 上から真下へ
  - yoko（横薙ぎ）: 水平に
  - tsuki（突き）: 正面へまっすぐ伸びて戻る
  - kaiten（回転斬り）: 体幹が大きく回り、軌跡が体を一周する
- bite / claw / tail_swing（非人型）… S
- charge（突進）… R: 短時間の急加速

## 4. 防御・反応
- guard / dodge_L / dodge_R / dodge_back … R+S
- hit_light / hit_heavy（被弾）… S: 急な減速と体幹の反り
- knockdown / getup / death … R: 重心の高さの大きな変化

## 5. 動作・姿勢
- reach_up / reach_down（手を伸ばす）… R: 手と頭・腰の位置関係
- pickup / throw … S
- sit / lie / stand_up … R: 重心の高さと接地部位
- look_around / gesture / emote … S

## 6. 強さ・質感（数値から段階付け）
- intensity: low / mid / high … R: 速度・加速度の大きさ
- tempo: slow / normal / fast … R: 周期、DTWの時間伸縮率
- side: L / R / both … R: どちらの手足が主に動いたか
- body_type: biped / quadruped / bird / other … R: 既存の体型判定
