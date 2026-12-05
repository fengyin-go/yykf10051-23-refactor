# 查询条件职责测试：列表与导出共用同一份基础条件生成，口径一致、互不干扰。
from __future__ import annotations

import asyncio
import csv
import io
from urllib.parse import urlencode

from starlette.requests import Request

from app.routers import resource
from app.services import SERVICES

MARKING = SERVICES["marking"]
ROUGHNESS = SERVICES["roughness"]


def make_request(params: dict[str, str] | None = None) -> Request:
    return Request({
        "type": "http",
        "method": "GET",
        "path": "/api/test",
        "query_string": urlencode(params or {}).encode("ascii"),
        "headers": [],
    })


def list_page(module: str, params: dict[str, str] | None = None, page: int = 1, size: int = 20):
    return resource.list_entries(
        module, make_request(params), keyword=None, status=None, page=page, size=size)


async def _drain(body_iterator) -> list:
    return [chunk async for chunk in body_iterator]


def export_csv(module: str, params: dict[str, str] | None = None) -> list[list[str]]:
    response = resource.export_entries(module, make_request(params), keyword=None, status=None)
    chunks = [
        chunk.encode("utf-8") if isinstance(chunk, str) else chunk
        for chunk in asyncio.run(_drain(response.body_iterator))
    ]
    text = b"".join(chunks).decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def create_pair(number: str) -> None:
    """在两个检测模块里登记同编号记录，供分别读取核对。"""
    marking_entry, marking_missing = MARKING.create_entry({
        "标线编号": number, "标线类型": "热熔", "逆反射值": "150",
    })
    assert marking_entry is not None and not marking_missing
    roughness_entry, roughness_missing = ROUGHNESS.create_entry({
        "测量编号": number, "IRI值": "2.1", "测量长度": "1000",
    })
    assert roughness_entry is not None and not roughness_missing


class TestBaseConditions:
    def test_each_module_keeps_own_condition_fields(self):
        # 平整度测量与标线评估各用原本的检测查询条件
        params = {"标线编号": "A", "测量编号": "B"}
        assert MARKING.query_conditions(params) == {"标线编号": "A"}
        assert ROUGHNESS.query_conditions(params) == {"测量编号": "B"}

    def test_undefined_and_blank_conditions_ignored(self):
        conditions = MARKING.query_conditions({
            "标线编号": " MARK-0001 ",
            "未知条件": "x",
            "标线类型": "   ",
        })
        assert conditions == {"标线编号": "MARK-0001"}

    def test_each_call_returns_independent_conditions(self):
        # 列表、下载各自持有能独立继续的检测查询条件
        params = {"标线编号": "MARK-0001"}
        first = MARKING.query_conditions(params)
        second = MARKING.query_conditions(params)
        assert first == second and first is not second
        first["标线编号"] = "改动"
        assert second["标线编号"] == "MARK-0001"


class TestListAndExport:
    def test_page_size_only_limits_current_list(self):
        full = list_page("marking", {"标线编号": "MARK-000"})
        paged = list_page("marking", {"标线编号": "MARK-000"}, page=1, size=1)
        assert len(paged.items) == 1
        assert paged.total == full.total >= 3
        assert paged.items[0]["id"] == full.items[0]["id"]

    def test_export_not_limited_by_list_page_size(self):
        # 列表页大小只约束本次列表，CSV 仍给全部匹配行
        paged = list_page("marking", {"标线编号": "MARK-000"}, page=1, size=1)
        rows = export_csv("marking", {"标线编号": "MARK-000", "size": "1"})
        assert len(rows) - 1 == paged.total

    def test_undefined_condition_ignored_on_request(self):
        full = list_page("marking")
        weird = list_page("marking", {"不存在条件": "随便"})
        assert weird.total == full.total

    def test_cross_module_same_named_field_not_borrowed(self):
        # 一次处理不能引用另一检测模块同编号的字段配置
        assert list_page("marking", {"测量编号": "ROUG-0001"}).total == list_page("marking").total
        assert list_page("roughness", {"标线编号": "MARK-0001"}).total == list_page("roughness").total

    def test_same_number_read_from_each_module(self):
        # 编号相同时从两模块分别读取，各回各的字段
        create_pair("DUAL-0001")
        marking_page = list_page("marking", {"标线编号": "DUAL-0001"})
        assert marking_page.total >= 1
        assert all("标线类型" in item and "测量编号" not in item for item in marking_page.items)
        roughness_page = list_page("roughness", {"测量编号": "DUAL-0001"})
        assert roughness_page.total >= 1
        assert all("IRI值" in item and "标线编号" not in item for item in roughness_page.items)

    def test_export_uses_module_own_fields(self):
        # CSV 各给原本模块的全部匹配项及原字段
        create_pair("DUAL-0002")
        marking_rows = export_csv("marking", {"标线编号": "DUAL-0002"})
        assert marking_rows[0] == ["id", *MARKING.LIST_FIELDS, "status"]
        assert len(marking_rows) == 2
        roughness_rows = export_csv("roughness", {"测量编号": "DUAL-0002"})
        assert roughness_rows[0] == ["id", *ROUGHNESS.LIST_FIELDS, "status"]
        assert len(roughness_rows) == 2

    def test_list_and_export_share_condition_reading(self):
        # 导出文件和列表的当次条件口径保持一致
        create_pair("DUAL-0003")
        page = list_page("marking", {"标线编号": "DUAL-0003"})
        rows = export_csv("marking", {"标线编号": "DUAL-0003"})
        assert len(rows) - 1 == page.total >= 1

    def test_delivered_csv_reproducible_while_data_unchanged(self):
        # 确认过的旧 CSV 原样可取：相同条件、数据未变，重试结果一致
        first = export_csv("marking", {"标线编号": "MARK-000"})
        second = export_csv("marking", {"标线编号": "MARK-000"})
        assert first == second
        assert len(first) > 1

    def test_redo_after_new_record_reflects_current_data(self):
        # 中断后按原查询条件重办，结果反映当前真实记录数
        before = export_csv("marking", {"标线编号": "REDO-0001"})
        entry, missing = MARKING.create_entry({
            "标线编号": "REDO-0001", "标线类型": "冷漆", "逆反射值": "120",
        })
        assert entry is not None and not missing
        after = export_csv("marking", {"标线编号": "REDO-0001"})
        assert len(after) == len(before) + 1
