"""
test_ui_all_buttons.py
Kiểm thử tự động TẤT CẢ các Tab, Nút Header, Nút Camera, Nút Ghi Nhanh, Modal & Responsive Mobile
trên giao diện thật http://localhost:8080 bằng Playwright (0 lỗi JS console, 0 tràn khung).
"""

import json
import sys
import time
from datetime import datetime
from playwright.sync_api import sync_playwright

URL = "http://localhost:8080/"
UI_RESULTS = []


def rec(group: str, label: str, ok: bool, detail: str = ""):
    UI_RESULTS.append({"group": group, "label": label, "passed": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] [UI:{group}] {label} -> {detail}")


def dismiss_any_modal(page):
    page.evaluate("""() => {
        if (typeof dismissVaccineModal === 'function') {
            try { dismissVaccineModal(); } catch (e) {}
        }
        document.querySelectorAll('[id*="modal"]').forEach(m => {
            if (m.classList.contains('fixed') && !m.classList.contains('hidden')) {
                m.classList.add('hidden');
            }
        });
    }""")
    page.wait_for_timeout(120)


def run_ui_qa():
    console_errors = []
    page_errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        # 1. DESKTOP (1280x900)
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        page = ctx.new_page()
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        resp = page.goto(URL, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(2000)
        rec("Load", "Tải trang chính Desktop (1280x900)", resp.status == 200, f"HTTP {resp.status}")
        dismiss_any_modal(page)

        # Check horizontal overflow on Desktop
        ov = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 2")
        rec("Layout", "Không tràn ngang Desktop (1280px)", ov, f"scrollW<=innerW: {ov}")

        # Check Apache ECharts 3 live graphs rendered
        echarts_cnt = page.evaluate("() => document.querySelectorAll('#v3-clinical-charts-panel canvas').length")
        rec("Charts", "3 Biểu đồ Apache ECharts (Nhịp thở WHO, Nghiêng đầu 3D, 7 ngày Ngủ & Ho)", echarts_cnt >= 3, f"canvas_count={echarts_cnt}")

        # Test ALL 7 Navigation Tabs
        tabs = [
            ("tab-btn-live", "tab-live", "Tab 1: Camera & Tổng quan"),
            ("tab-btn-toggles", "tab-toggles", "Tab 2: Bật / Tắt AI"),
            ("tab-btn-sleep", "tab-sleep", "Tab 3: Giấc Ngủ AAP"),
            ("tab-btn-growth", "tab-growth", "Tab 4: Tăng Trưởng WHO"),
            ("tab-btn-vaccine", "tab-vaccine", "Tab 5: Tiêm Chủng"),
            ("tab-btn-moments", "tab-moments", "Tab 6: Khoảnh Khắc"),
            ("tab-btn-recordings", "tab-recordings", "Tab 7: Video Sự Kiện"),
        ]
        for btn_id, sec_id, name in tabs:
            try:
                dismiss_any_modal(page)
                page.locator(f"#{btn_id}").click(timeout=4000)
                page.wait_for_timeout(250)
                vis = page.locator(f"#{sec_id}").is_visible()
                rec("Tabs", name, vis, f"#{sec_id} visible={vis}")
            except Exception as e:
                rec("Tabs", name, False, repr(e))

        # Return to Tab 1 (Live)
        page.locator("#tab-btn-live").click()
        page.wait_for_timeout(300)

        # Test Header Buttons & Modals
        header_tests = [
            ("button[onclick='openMobileHubModal()']", "Nút Header: Kết Nối Điện Thoại (QR / 4G)"),
            ("#header-license-btn", "Nút Header: Bản quyền phần mềm"),
            ("button[onclick='toggleMusicModal()']", "Nút Header: Nhạc ru & Tiếng ồn trắng"),
            ("#header-calib-btn", "Nút Header: Hiệu chuẩn góc Camera 3D"),
            ("button[onclick='openSettingsModal()']", "Nút Header: Cài đặt Hệ thống & Hồ sơ Bé"),
        ]
        for sel, label in header_tests:
            try:
                dismiss_any_modal(page)
                page.locator(sel).first.click(timeout=4000)
                page.wait_for_timeout(250)
                # Check if any modal became visible
                any_modal = page.evaluate("""() => {
                    return Array.from(document.querySelectorAll('[id*="modal"]'))
                        .some(el => !el.classList.contains('hidden') && getComputedStyle(el).display !== 'none');
                }""")
                rec("Header", label, any_modal, f"modal_opened={any_modal}")
                dismiss_any_modal(page)
            except Exception as e:
                rec("Header", label, False, repr(e))

        # Test Theme Toggle (Dark -> Light -> Dark)
        try:
            before_dark = page.evaluate("() => document.documentElement.classList.contains('dark')")
            page.locator("#header-theme-btn").click()
            page.wait_for_timeout(200)
            after_toggle = page.evaluate("() => document.documentElement.classList.contains('dark')")
            page.locator("#header-theme-btn").click()
            page.wait_for_timeout(200)
            rec("Header", "Nút Header: Chuyển Sáng / Tối (Theme Toggle)", before_dark != after_toggle,
                f"before={before_dark}, toggled={after_toggle}")
        except Exception as e:
            rec("Header", "Nút Header: Chuyển Sáng / Tối", False, repr(e))

        # Test Language Switcher (VI <-> EN -> VI)
        try:
            l1 = page.locator("#header-lang-label").inner_text().strip()
            page.locator("#header-lang-btn").click()
            page.wait_for_timeout(250)
            l2 = page.locator("#header-lang-label").inner_text().strip()
            page.locator("#header-lang-btn").click()
            page.wait_for_timeout(250)
            rec("Header", "Nút Header: Chuyển Ngôn ngữ (VI / EN)", l1 != l2, f"{l1} -> {l2} -> VI")
        except Exception as e:
            rec("Header", "Nút Header: Chuyển Ngôn ngữ (VI / EN)", False, repr(e))

        # Test Security Link Rotate button presence
        rot_vis = page.locator("#header-rotate-key-btn").is_visible()
        rec("Header", "Nút Header: Đổi Link Bảo Mật 1 chạm (Ổ khóa)", rot_vis, f"visible={rot_vis}")

        # Test Doctor PDF Report page (/api/health/doctor-report)
        try:
            p2 = ctx.new_page()
            r_pdf = p2.goto("http://localhost:8080/api/health/doctor-report", wait_until="domcontentloaded", timeout=10000)
            body_txt = p2.inner_text("body")
            ok_pdf = r_pdf.status == 200 and ("HỒ SƠ TÓM TẮT THEO DÕI NHI KHOA" in body_txt or "PEDIATRIC HOME TELEMETRY" in body_txt) and "WHO IMCI" in body_txt
            rec("Clinical", "Trang Báo cáo Bác sĩ A4 (WHO IMCI / SBAR PDF)", ok_pdf, f"HTTP {r_pdf.status}")
            p2.close()
        except Exception as e:
            rec("Clinical", "Trang Báo cáo Bác sĩ A4 (WHO IMCI / SBAR PDF)", False, repr(e))

        # Test Camera Action Buttons (Safe non-destructive checks)
        cam_btns = [
            ("#talkback-btn", "Nút Camera: Nói Với Bé (Intercom 2 chiều)"),
            ("#live-audio-btn", "Nút Camera: Nghe Phòng trực tiếp"),
            ("button[onclick='takeManualSnapshot()']", "Nút Camera: Chụp Ảnh kỷ niệm"),
            ("button[onclick='reconnectStream()']", "Nút Camera: Làm Mới luồng video"),
            ("#btn-ai-calibrate", "Nút Camera: Tự Căn Nôi AI"),
            ("#btn-toggle-safe-zone-edit", "Nút Camera: Chỉnh Khung Nôi 4 góc"),
        ]
        for sel, label in cam_btns:
            el = page.locator(sel).first
            ok = el.is_visible() and el.is_enabled()
            rec("CameraBar", label, ok, f"visible_enabled={ok}")

        # Test Safe Zone Editor toggle open/cancel
        try:
            page.locator("#btn-toggle-safe-zone-edit").click()
            page.wait_for_timeout(200)
            sz_vis = page.locator("#safe-zone-editor-controls").is_visible()
            if sz_vis:
                page.locator("button[onclick='cancelSafeZoneEdit()']").click()
                page.wait_for_timeout(150)
            rec("CameraBar", "Mở & Hủy trình chỉnh sửa 4 góc Khung Nôi", sz_vis, f"editor_shown={sz_vis}")
        except Exception as e:
            rec("CameraBar", "Mở & Hủy trình chỉnh sửa 4 góc Khung Nôi", False, repr(e))

        # Test 5 Quick Health Log Buttons presence & enabled
        quick_btns = [
            ("cough", "Ghi nhanh: Bé Ho"),
            ("choke", "Ghi nhanh: Sặc Sữa"),
            ("spit_up", "Ghi nhanh: Trớ Sữa"),
            ("feed", "Ghi nhanh: Cữ Bú"),
            ("burp", "Ghi nhanh: Ợ Hơi"),
        ]
        for ev, label in quick_btns:
            el = page.locator(f"button[onclick=\"quickLogHealthEvent('{ev}')\"]").first
            ok = el.is_visible() and el.is_enabled()
            rec("QuickLog", label, ok, f"visible_enabled={ok}")

        # 2. MOBILE VIEWPORT (390x844 — iPhone 14)
        mctx = browser.new_context(viewport={"width": 390, "height": 844})
        mpage = mctx.new_page()
        mpage.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        mpage.on("pageerror", lambda err: page_errors.append(str(err)))
        mresp = mpage.goto(URL, wait_until="domcontentloaded", timeout=20000)
        mpage.wait_for_timeout(1800)
        dismiss_any_modal(mpage)
        m_ov = mpage.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 2")
        m_bottom_nav = mpage.evaluate("() => Array.from(document.querySelectorAll('nav')).some(n => n.className.includes('fixed bottom-0') && getComputedStyle(n).display !== 'none')")
        rec("Mobile", "Hiển thị chuẩn iPhone 390px (Không tràn ngang + Có Bottom Nav)", mresp.status == 200 and m_ov and m_bottom_nav,
            f"HTTP {mresp.status}, no_overflow={m_ov}, bottom_nav={m_bottom_nav}")

        browser.close()

    # Check 0 JS errors
    rec("Stability", "0 Lỗi JavaScript Console & Uncaught Page Error",
        len(console_errors) == 0 and len(page_errors) == 0,
        f"console_errors={len(console_errors)}, page_errors={len(page_errors)}")

    passed = sum(1 for r in UI_RESULTS if r["passed"])
    total = len(UI_RESULTS)
    print(f"\n=== UI QA SUMMARY: {passed}/{total} PASSED ===")
    if console_errors:
        print("Console errors:", console_errors[:5])
    if page_errors:
        print("Page errors:", page_errors[:5])
    with open("/Volumes/SSD/WORK/baby_monitor/qa_ui_results.json", "w", encoding="utf-8") as f:
        json.dump({
            "timestamp": datetime.now().isoformat(),
            "passed": passed,
            "total": total,
            "console_errors": console_errors,
            "page_errors": page_errors,
            "results": UI_RESULTS,
        }, f, ensure_ascii=False, indent=2)
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    run_ui_qa()
