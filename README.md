# 국방·ICT 입찰공고 모니터링

방위사업청, 국방부, 국방전자조달, 조달청 서울지방조달청, 나라장터, ADD, 군수사, 국방기술진흥연구소, 국방기술품질원, IITP, NIA, NIPA, KEIT의 ICT 관련 입찰공고를 모아 정적 페이지로 보여 줍니다.

서버는 없습니다. GitHub Actions가 평일 오전 9시와 오후 2시(한국시간)에 수집기를 실행하고, 결과를 GitHub Pages에 올립니다. 저장소가 공개이면 호스팅 비용은 없습니다.

사이트 주소: <https://zl2su.github.io/Bid_monitor/>

## 처음 한 번만 하면 되는 일

워크플로 파일은 기본 브랜치(`main`)에 있어야 예약 실행과 Pages 배포가 시작됩니다. 아래 순서대로 진행하세요.

1. 이 변경을 `main`에 병합합니다.
2. **Actions 쓰기 권한.** `Settings` → `Actions` → `General` → `Workflow permissions`에서 **Read and write permissions**를 선택하고 저장합니다. 이 권한이 있어야 실행할 때마다 `data/seen.json`을 커밋해 ‘지난 확인 이후 신규’를 구분합니다. 조직에서 이 설정을 잠가 두었다면 저장소 관리자에게 같은 권한을 요청하세요.
3. **Pages 켜기.** `Settings` → `Pages` → `Build and deployment` → **Source: GitHub Actions**를 선택합니다. 목록에 GitHub Actions가 없으면 1번 병합이 `main`에 반영됐는지 확인한 뒤 페이지를 새로고침하세요. 코드만으로는 Pages를 켤 수 없습니다. 공식 배포 액션도 `GITHUB_TOKEN`으로는 사이트 기능을 켜지 못합니다.
4. **API 키 시크릿.** 아래 ‘API 키 등록’을 따릅니다. 키가 아직 없어도 3번까지 한 뒤 워크플로를 실행하면 됩니다. 게시판으로 수집하는 IITP, NIA, NIPA, KEIT는 동작하고, API 9개 출처는 `API 키 대기`로 표시됩니다.
5. **첫 실행.** `Actions` → `입찰공고 수집 및 배포` → **Run workflow** → **Run workflow**. 배포 작업까지 초록색이 되면 위 주소에서 페이지가 열립니다. 배포 단계만 실패한 실행은 Pages를 켠 뒤 같은 워크플로를 다시 실행하면 됩니다.

이후에는 평일 09:00과 14:00(KST)에 자동으로 다시 수집합니다. 공휴일이어도 평일이면 실행됩니다. GitHub 예약 작업은 수분 늦어질 수 있습니다.

## API 키 등록

나라장터와 국방전자조달 공고는 공공데이터포털 API로 받습니다. [공공데이터포털](https://www.data.go.kr/)에서 아래 두 서비스의 활용을 신청한 뒤 **일반 인증키(Decoding)** 를 복사합니다. Encoding 키를 넣으면 한 번 더 인코딩되어 호출이 실패합니다.

- 조달청_나라장터 입찰공고정보서비스 — <https://www.data.go.kr/data/15129394>
- 방위사업청_군수품조달정보 입찰공고_GW — <https://www.data.go.kr/data/15158416>

GitHub에 키를 넣는 위치:

`Settings` → `Secrets and variables` → `Actions` → **New repository secret**

- Name: `DATA_GO_KR_SERVICE_KEY`
- Secret: 발급받은 일반 인증키(Decoding)

저장소 파일에는 키를 적지 마세요. `keys.json`은 `.gitignore`에 들어 있어 커밋되지 않습니다. Actions 로그와 사이트 JSON에도 키가 남지 않도록 수집기가 지웁니다.

키가 없으면 방위사업청, 국방부, 국방전자조달, 조달청 서울, 나라장터, ADD, 군수사, 국기연, 기품원은 상태 `API 키 대기`입니다. IITP, NIA, NIPA, KEIT 게시판 수집은 키와 관계없이 실행됩니다.

## 워크플로를 수동으로 실행

1. 저장소의 **Actions** 탭을 엽니다.
2. 왼쪽에서 **입찰공고 수집 및 배포**를 선택합니다.
3. 오른쪽 **Run workflow**를 누르고, 브랜치는 `main`인 상태로 **Run workflow**를 다시 누릅니다.

키를 방금 넣었다면 이 수동 실행으로 API 출처가 바로 채워집니다. 예약 실행을 기다리지 않아도 됩니다.

## 키워드 수정

수집 조건은 `config.json`에 있습니다. `main`에 반영되면 다음 실행부터 적용됩니다. 적용을 바로 확인하려면 위의 수동 실행을 한 번 돌리면 됩니다.

- `ict_keywords`: 제목에 이 단어가 하나라도 있으면 후보가 됩니다. 영문은 대소문자를 구분하지 않습니다.
- `exclude_keywords`: 제목에 포함되면 빼는 단어입니다. 낙찰·개찰 결과, 취소 공고, 청소·급식처럼 ICT 사업이 아닌 항목을 거릅니다.
- `defense_keywords`: 나라장터 공고를 국방 관련으로 볼 때 쓰는 단어입니다.
- `g2b_require_defense_or_target`: `true`이면 나라장터 공고는 대상 기관이거나 국방 키워드가 있을 때만 담습니다.
- `lookback_days`: 조회 기간(일)입니다. 기본 21일입니다.
- `closing_soon_days`: ‘3일 내 마감’ 기준입니다. 기본 3일입니다.
- `agency_tags`: 기관명 일부를 화면의 출처 이름으로 바꿉니다.

예를 들어 `ict_keywords` 배열에 `"양자"`를 넣고 `main`에 푸시하면, 다음 수집부터 제목에 ‘양자’가 들어간 공고도 포함됩니다.

## 이 컴퓨터에서 실행

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 run.py
python3 -m http.server 8000 --directory site
```

브라우저에서 <http://127.0.0.1:8000> 을 열면 방금 만든 `site/data.json`으로 페이지가 그려집니다.

로컬에서 API까지 부르려면 프로젝트 루트에 `keys.json`을 만듭니다. 이 파일은 git에 올라가지 않습니다.

```json
{
  "data_go_kr_service_key": "일반인증키_Decoding"
}
```

환경 변수 `DATA_GO_KR_SERVICE_KEY`가 있으면 그 값을 먼저 씁니다. 예전 이름 `DATA_GO_KR_KEY`도 읽습니다. Actions에 등록하는 시크릿 이름은 `DATA_GO_KR_SERVICE_KEY`입니다.

## 수집 결과 파일

| 파일 | 역할 |
| --- | --- |
| `site/data.json` | 페이지가 읽는 수집 결과. Pages에 함께 배포됩니다. |
| `data/latest.json` | 같은 결과의 저장용 복사본 |
| `data/seen.json` | 이미 본 공고 ID. 다음 실행에서 신규를 가립니다. |
| `data/detail_cache.json` | 상세 페이지에서 읽은 마감·금액. 같은 글을 매번 다시 열지 않습니다. |

워크플로가 이 파일들을 `main`에 커밋합니다. 첫 수집에서는 보이는 공고를 모두 기존 목록으로 두고, 그다음 실행부터 새 ID만 신규로 표시합니다.

## 화면

페이지 제목은 ‘국방·ICT 입찰공고 모니터링’입니다. 표 열은 구분, 사업명(원문 링크), 공고·수요기관, 출처, 금액, 마감입니다. 마감이 빠른 순으로 정렬하고, 마감을 읽지 못한 공고는 아래로 둡니다. 출처·기관 필터, 검색, ‘3일 내 마감’, ‘신규만’으로 걸러 볼 수 있습니다. 마지막 갱신 시각은 한국시간입니다.

일부 `.go.kr` 사이트는 해외 IP를 막습니다. 그때는 기관 홈페이지 직접 접속이 실패로 남고, 해당 공고는 API 키가 연결된 뒤에 나라장터·국방전자조달 쪽으로 채워집니다.
