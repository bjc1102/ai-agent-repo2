from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools import filing_index as filing


RECEIPT = "20261030000113"
OTHER_RECEIPT = "20261030000114"


class FilingTableTests(TestCase):
    def setUp(self):
        db = Path(self.enterContext(TemporaryDirectory())) / "chroma"
        self.enterContext(patch.object(filing, "DB_DIR", db))
        self.embed = self.enterContext(patch.object(filing, "_embed_question", return_value=[1.0, 0.0]))
        self.collection = filing.chromadb.PersistentClient(path=str(db)).create_collection(
            filing.COLLECTION_NAME, embedding_function=None,
        )
        # Keep numeric rows outside the five vector matches. Use reverse insertion to exercise ID ordering.
        table = [
            (31, 14, "(나) 수요예측 신청가격 분포"),
            (31, 11, "경쟁률 28.64 840.86"),
            (31, 10, "신청수량 1,280,209,493"),
            (31, 6, "구분 기관투자자 합계"),
            (31, 5, "(가) 수요예측 참여내역"),
            (32, 10, "구분 신청수량"),
            (32, 9, "(다) 의무보유확약기간별 수요예측 참여내역"),
            (32, 15, "전자공시시스템 dart.fss.or.kr Page 31"),
            (33, 16, "(라) 주당 확정공모가액의 결정"),
            (33, 17, "다른 구역의 설명"),
            (33, 14, "계 2,236 1,280,209,493"),
            (33, 13, "미확약 1,907 1,067,624,493"),
            (33, 9, "6개월 확약 16 14,459,500"),
        ]
        for receipt, rows, vector in (
            (RECEIPT, table, [0.0, 1.0]),
            (RECEIPT, [(15, index, f"일반 설명 {index}") for index in range(1, 7)], [1.0, 0.0]),
            (OTHER_RECEIPT, [(31, 1, "(가) 수요예측 참여내역"), (31, 2, "다른 접수번호의 수치")], [1.0, 0.0]),
        ):
            self.collection.add(
                ids=[f"{receipt}-{page}-{index}" for page, index, _ in rows],
                documents=[text for _, _, text in rows],
                metadatas=[{"receipt_no": receipt, "page": page, "company": "예시기업"} for page, _, _ in rows],
                embeddings=[vector] * len(rows),
            )

    def test_price_lookup_adds_distinct_price_tables_only_from_selected_filing(self):
        def row(price):
            return f"구분  내용\n주당 공모희망가액  10,000원 ~ 12,000원\n확정공모가액  {price}원"

        for receipt, page, price in ((RECEIPT, 70, "12,000"), (RECEIPT, 71, "12,000"),
                                     (RECEIPT, 72, "11,000"), (OTHER_RECEIPT, 80, "99,000")):
            self.collection.add(ids=[f"{receipt}-{page}-0"], documents=[row(price)],
                                metadatas=[{"receipt_no": receipt, "page": page, "company": "예시기업"}],
                                embeddings=[[0.0, 1.0]])

        def pages(question, enabled):
            result = filing.search_filing(RECEIPT, question, include_price_table=enabled)
            return [item["page"] for item in result["evidence"] if item["page"] >= 70]

        self.assertEqual(pages("확정 공모가와 밴드를 확인해줘", True), [70, 72])
        self.assertEqual(pages("확정 공모가와 밴드를 확인해줘", False), [])
        self.assertEqual(pages("기관 경쟁률", True), [])

    def test_institutional_reaction_returns_ordered_rows_from_the_same_filing(self):
        question = "그 종목의 기관 반응은 어땠어?"
        result = filing.search_filing(RECEIPT, question)
        self.embed.assert_called_once_with(question)
        tables = {item["page"]: item["text"] for item in result["evidence"] if item["page"] != 15}
        self.assertEqual(list(tables), [31, 32, 33])
        self.assertEqual(tables[31].splitlines(), ["(가) 수요예측 참여내역", "구분 기관투자자 합계",
                                                  "신청수량 1,280,209,493", "경쟁률 28.64 840.86"])
        self.assertEqual(tables[32].splitlines(), ["(다) 의무보유확약기간별 수요예측 참여내역", "구분 신청수량"])
        self.assertEqual(tables[33].splitlines(), ["6개월 확약 16 14,459,500", "미확약 1,907 1,067,624,493",
                                                  "계 2,236 1,280,209,493"])

    def test_unrelated_question_keeps_the_five_vector_matches(self):
        result = filing.search_filing(RECEIPT, "청약일은 언제야?")
        self.assertEqual(len(result["evidence"]), 5)
        self.assertTrue(all(item["text"].startswith("일반 설명") for item in result["evidence"]))
