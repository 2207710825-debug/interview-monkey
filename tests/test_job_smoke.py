"""真实本地浏览器冒烟；复用 EXE 自检入口，不连接用户的招聘浏览器。"""
from engine.jobs.smoke import run_smoke


def test_packaging_smoke_workflow_with_real_local_dom():
    result = run_smoke()
    assert result["ok"], result.get("error")
    assert len(result["checks"]) == 9
    assert result["completed_counts"] == {"scanned": 4, "skipped": 3, "processed": 1,
                                          "drafted": 1, "sent": 1}
    assert result["external_messages_sent"] == 0
    assert result["events"][-1]["state"] == "stopped"
