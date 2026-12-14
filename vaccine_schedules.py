# -*- coding: utf-8 -*-
"""
BabyGuard AI (v3.1.4) — Multi-Country Immunization Schedules
Provides region-appropriate infant vaccination reference schedules (0–24 months):
  - vn_moh     : Vietnam (Ministry of Health — VN EPI + Recommended Private)
  - us_cdc     : United States (CDC Recommended Child Immunization Schedule — NO BCG/JE)
  - uk_nhs     : United Kingdom (NHS Routine Childhood Immunisations — NO routine BCG/JE)
  - who_global : WHO Global Essential Immunization Reference
  - custom_only: Custom Only (build 100% from your local pediatrician's card)
"""
from __future__ import annotations

SCHEDULE_METADATA = {
    "vn_moh": {
        "code": "vn_moh",
        "label_vi": "🇻🇳 Việt Nam (Bộ Y Tế — TCMR & Dịch vụ)",
        "label_en": "🇻🇳 Vietnam (Ministry of Health EPI)",
        "authority_vi": "Tham khảo Thông tư Bộ Y Tế Việt Nam & Phác đồ Vắc-xin Dịch vụ. Luôn đối chiếu sổ tiêm của bác sĩ Nhi khoa.",
        "authority_en": "Reference: Vietnam Ministry of Health EPI. Always follow your local pediatrician's immunization card.",
    },
    "us_cdc": {
        "code": "us_cdc",
        "label_vi": "🇺🇸 Hoa Kỳ (CDC Immunization Schedule)",
        "label_en": "🇺🇸 United States (CDC Schedule)",
        "authority_vi": "Tham khảo lịch tiêm chủng CDC Hoa Kỳ (không bao gồm Lao BCG / Viêm não Nhật Bản). Luôn đối chiếu bác sĩ địa phương.",
        "authority_en": "Reference: US CDC Recommended Child Immunization Schedule (0–24 mos). Always confirm with your pediatrician.",
    },
    "uk_nhs": {
        "code": "uk_nhs",
        "label_vi": "🇬🇧 Vương quốc Anh (NHS UK Schedule)",
        "label_en": "🇬🇧 United Kingdom (NHS Schedule)",
        "authority_vi": "Tham khảo lịch tiêm chủng định kỳ NHS Vương quốc Anh (8–12–16 tuần & 12 tháng). Luôn đối chiếu sổ Red Book.",
        "authority_en": "Reference: UK NHS Routine Childhood Immunisation Schedule (8/12/16 wks & 1 yr). Always confirm with your GP / Red Book.",
    },
    "who_global": {
        "code": "who_global",
        "label_vi": "🌍 Quốc tế (WHO Global Reference)",
        "label_en": "🌍 Global Reference (WHO Essential)",
        "authority_vi": "Tham khảo lịch tiêm thiết yếu toàn cầu của WHO. Ba mẹ có thể tự thêm mũi theo quy định quốc gia đang sinh sống.",
        "authority_en": "Reference: WHO Global Essential Immunization milestones. Add country-specific vaccines anytime using '+ Add Custom Vaccine'.",
    },
    "custom_only": {
        "code": "custom_only",
        "label_vi": "✏️ Tự nhập theo sổ bác sĩ (Custom Only)",
        "label_en": "✏️ Custom Only (My Pediatrician's Card)",
        "authority_vi": "Chế độ tự nhập hoàn toàn theo sổ tiêm của bác sĩ địa phương (Úc, Canada, Đức, Nhật, Singapore...).",
        "authority_en": "Blank custom tracker — add your exact local vaccines (Australia, Canada, EU, Japan, Singapore, etc.) via '+ Add Custom Vaccine'.",
    },
}

US_CDC_MILESTONES = [
    {
        "id": "milestone_birth",
        "name": "Birth (0–30 Days)",
        "target_days": 1,
        "months": 0,
        "badge_color": "emerald",
        "description": "First hospital immunization within 24 hours of birth (US CDC)",
        "vaccines": [
            {
                "id": "us_hepb_1",
                "name": "Hepatitis B (HepB — Dose 1)",
                "disease": "Protects against Hepatitis B virus infection",
                "type": "IM Injection",
                "category": "CDC Routine",
                "schedule_hint": "Within 24 hours of birth"
            }
        ]
    },
    {
        "id": "milestone_2m",
        "name": "2 Months (CDC Milestone)",
        "target_days": 60,
        "months": 2,
        "badge_color": "purple",
        "description": "Core 2-month well-baby visit immunizations (US CDC)",
        "vaccines": [
            {
                "id": "us_hepb_2",
                "name": "Hepatitis B (HepB — Dose 2)",
                "disease": "Hepatitis B (given at 1–2 months)",
                "type": "IM Injection",
                "category": "CDC Routine",
                "schedule_hint": "1 to 2 months of age"
            },
            {
                "id": "us_rv_1",
                "name": "Rotavirus (RV — Dose 1)",
                "disease": "Severe infant diarrheal illness",
                "type": "Oral Drops",
                "category": "CDC Routine",
                "schedule_hint": "2 months (RotaTeq or Rotarix)"
            },
            {
                "id": "us_dtap_1",
                "name": "DTaP (Dose 1)",
                "disease": "Diphtheria, Tetanus, and Acellular Pertussis (Whooping Cough)",
                "type": "IM Injection",
                "category": "CDC Routine",
                "schedule_hint": "2 months"
            },
            {
                "id": "us_hib_1",
                "name": "Hib (Dose 1)",
                "disease": "Haemophilus influenzae type b",
                "type": "IM Injection",
                "category": "CDC Routine",
                "schedule_hint": "2 months"
            },
            {
                "id": "us_pcv_1",
                "name": "Pneumococcal Conjugate (PCV15/20 — Dose 1)",
                "disease": "Pneumococcal pneumonia, meningitis, ear infections",
                "type": "IM Injection",
                "category": "CDC Routine",
                "schedule_hint": "2 months"
            },
            {
                "id": "us_ipv_1",
                "name": "Inactivated Poliovirus (IPV — Dose 1)",
                "disease": "Poliomyelitis",
                "type": "IM Injection",
                "category": "CDC Routine",
                "schedule_hint": "2 months"
            }
        ]
    },
    {
        "id": "milestone_4m",
        "name": "4 Months (CDC Milestone)",
        "target_days": 120,
        "months": 4,
        "badge_color": "blue",
        "description": "4-month well-baby booster doses (US CDC)",
        "vaccines": [
            {"id": "us_rv_2", "name": "Rotavirus (RV — Dose 2)", "disease": "Severe infant diarrheal illness", "type": "Oral Drops", "category": "CDC Routine", "schedule_hint": "4 months"},
            {"id": "us_dtap_2", "name": "DTaP (Dose 2)", "disease": "Diphtheria, Tetanus, Pertussis", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "4 months"},
            {"id": "us_hib_2", "name": "Hib (Dose 2)", "disease": "Haemophilus influenzae type b", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "4 months"},
            {"id": "us_pcv_2", "name": "Pneumococcal (PCV15/20 — Dose 2)", "disease": "Pneumococcal disease", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "4 months"},
            {"id": "us_ipv_2", "name": "Polio (IPV — Dose 2)", "disease": "Poliomyelitis", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "4 months"}
        ]
    },
    {
        "id": "milestone_6m",
        "name": "6 Months (CDC Milestone)",
        "target_days": 180,
        "months": 6,
        "badge_color": "teal",
        "description": "6-month well-baby visit & seasonal flu eligibility (US CDC)",
        "vaccines": [
            {"id": "us_dtap_3", "name": "DTaP (Dose 3)", "disease": "Diphtheria, Tetanus, Pertussis", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "6 months"},
            {"id": "us_pcv_3", "name": "Pneumococcal (PCV15/20 — Dose 3)", "disease": "Pneumococcal disease", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "6 months"},
            {"id": "us_ipv_3", "name": "Polio (IPV — Dose 3)", "disease": "Poliomyelitis (6–18 months)", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "6 to 18 months"},
            {"id": "us_hepb_3", "name": "Hepatitis B (HepB — Dose 3)", "disease": "Hepatitis B (6–18 months)", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "6 to 18 months"},
            {"id": "us_flu_1", "name": "Influenza (Annual Flu Shot)", "disease": "Seasonal influenza", "type": "IM Injection", "category": "CDC Annual", "schedule_hint": "Annually starting at 6 months"}
        ]
    },
    {
        "id": "milestone_12m",
        "name": "12–15 Months (First Birthday Visit)",
        "target_days": 365,
        "months": 12,
        "badge_color": "amber",
        "description": "Key 12–15 month immunizations including MMR, Chickenpox & HepA (US CDC)",
        "vaccines": [
            {"id": "us_mmr_1", "name": "MMR (Dose 1)", "disease": "Measles, Mumps, and Rubella", "type": "Subcutaneous / IM", "category": "CDC Routine", "schedule_hint": "12 to 15 months"},
            {"id": "us_var_1", "name": "Varicella (Chickenpox — Dose 1)", "disease": "Chickenpox (Varicella-zoster)", "type": "Subcutaneous", "category": "CDC Routine", "schedule_hint": "12 to 15 months"},
            {"id": "us_hepa_1", "name": "Hepatitis A (HepA — Dose 1)", "disease": "Hepatitis A (2-dose series, 6 mos apart)", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "12 to 23 months"},
            {"id": "us_hib_b", "name": "Hib (Booster Dose)", "disease": "Haemophilus influenzae type b", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "12 to 15 months"},
            {"id": "us_pcv_b", "name": "Pneumococcal (PCV15/20 — Dose 4)", "disease": "Pneumococcal disease booster", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "12 to 15 months"}
        ]
    },
    {
        "id": "milestone_18m",
        "name": "15–18 Months (Booster Visit)",
        "target_days": 540,
        "months": 18,
        "badge_color": "rose",
        "description": "15–18 month follow-up boosters (US CDC)",
        "vaccines": [
            {"id": "us_dtap_4", "name": "DTaP (Dose 4)", "disease": "Diphtheria, Tetanus, Pertussis booster", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "15 to 18 months"},
            {"id": "us_hepa_2", "name": "Hepatitis A (HepA — Dose 2)", "disease": "Hepatitis A completion dose", "type": "IM Injection", "category": "CDC Routine", "schedule_hint": "6 months after Dose 1"}
        ]
    },
]

UK_NHS_MILESTONES = [
    {
        "id": "milestone_2m",
        "name": "8 Weeks (NHS Routine)",
        "target_days": 56,
        "months": 2,
        "badge_color": "purple",
        "description": "First routine GP/nurse immunisations at 8 weeks (UK NHS)",
        "vaccines": [
            {"id": "uk_6in1_1", "name": "6-in-1 Vaccine (Dose 1)", "disease": "Diphtheria, Hepatitis B, Hib, Polio, Tetanus, Whooping Cough", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "8 weeks"},
            {"id": "uk_rota_1", "name": "Rotavirus (Dose 1)", "disease": "Rotavirus gastroenteritis", "type": "Oral Drops", "category": "NHS Routine", "schedule_hint": "8 weeks"},
            {"id": "uk_menb_1", "name": "MenB Vaccine (Dose 1)", "disease": "Meningococcal group B disease", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "8 weeks (liquid paracetamol advised per NHS)"}
        ]
    },
    {
        "id": "milestone_3m",
        "name": "12 Weeks (NHS Routine)",
        "target_days": 84,
        "months": 3,
        "badge_color": "indigo",
        "description": "Second routine appointment at 12 weeks (UK NHS)",
        "vaccines": [
            {"id": "uk_6in1_2", "name": "6-in-1 Vaccine (Dose 2)", "disease": "Diphtheria, HepB, Hib, Polio, Tetanus, Whooping Cough", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "12 weeks"},
            {"id": "uk_rota_2", "name": "Rotavirus (Dose 2)", "disease": "Rotavirus gastroenteritis", "type": "Oral Drops", "category": "NHS Routine", "schedule_hint": "12 weeks"},
            {"id": "uk_pcv_1", "name": "Pneumococcal (PCV — Dose 1)", "disease": "Pneumococcal infections", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "12 weeks"}
        ]
    },
    {
        "id": "milestone_4m",
        "name": "16 Weeks (NHS Routine)",
        "target_days": 112,
        "months": 4,
        "badge_color": "blue",
        "description": "Third infant appointment at 16 weeks (UK NHS)",
        "vaccines": [
            {"id": "uk_6in1_3", "name": "6-in-1 Vaccine (Dose 3)", "disease": "Diphtheria, HepB, Hib, Polio, Tetanus, Whooping Cough", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "16 weeks"},
            {"id": "uk_menb_2", "name": "MenB Vaccine (Dose 2)", "disease": "Meningococcal group B disease", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "16 weeks"}
        ]
    },
    {
        "id": "milestone_12m",
        "name": "1 Year (12 Months — NHS Routine)",
        "target_days": 365,
        "months": 12,
        "badge_color": "amber",
        "description": "1-year booster visit including MMR & MenB booster (UK NHS)",
        "vaccines": [
            {"id": "uk_hib_menc", "name": "Hib/MenC Booster", "disease": "Haemophilus influenzae type b & Meningococcal C", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "12 months"},
            {"id": "uk_mmr_1", "name": "MMR Vaccine (Dose 1)", "disease": "Measles, Mumps, and Rubella", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "12 months"},
            {"id": "uk_pcv_b", "name": "Pneumococcal (PCV Booster)", "disease": "Pneumococcal infections booster", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "12 months"},
            {"id": "uk_menb_b", "name": "MenB Booster (Dose 3)", "disease": "Meningococcal group B booster", "type": "IM Injection", "category": "NHS Routine", "schedule_hint": "12 months"}
        ]
    },
]

WHO_GLOBAL_MILESTONES = [
    {
        "id": "milestone_birth",
        "name": "Birth (0–30 Days · WHO)",
        "target_days": 1,
        "months": 0,
        "badge_color": "emerald",
        "description": "Core birth-dose protection (WHO Essential Reference)",
        "vaccines": [
            {"id": "who_hepb_0", "name": "Hepatitis B (Birth Dose)", "disease": "Hepatitis B virus", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "Within 24 hours of birth"}
        ]
    },
    {
        "id": "milestone_2m",
        "name": "2 Months (Primary Series 1 · WHO)",
        "target_days": 60,
        "months": 2,
        "badge_color": "purple",
        "description": "Primary infant immunisation series — Dose 1",
        "vaccines": [
            {"id": "who_penta_1", "name": "DTP-HepB-Hib (Dose 1)", "disease": "Diphtheria, Tetanus, Pertussis, HepB, Hib", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "6–8 weeks"},
            {"id": "who_polio_1", "name": "Polio (IPV / OPV — Dose 1)", "disease": "Poliomyelitis", "type": "IM / Oral", "category": "WHO Essential", "schedule_hint": "6–8 weeks"},
            {"id": "who_pcv_1", "name": "Pneumococcal (PCV — Dose 1)", "disease": "Pneumococcal disease", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "6–8 weeks"},
            {"id": "who_rota_1", "name": "Rotavirus (Dose 1)", "disease": "Rotavirus gastroenteritis", "type": "Oral Drops", "category": "WHO Essential", "schedule_hint": "6–8 weeks"}
        ]
    },
    {
        "id": "milestone_4m",
        "name": "4 Months (Primary Series 2 · WHO)",
        "target_days": 120,
        "months": 4,
        "badge_color": "blue",
        "description": "Primary infant immunisation series — Dose 2",
        "vaccines": [
            {"id": "who_penta_2", "name": "DTP-HepB-Hib (Dose 2)", "disease": "Diphtheria, Tetanus, Pertussis, HepB, Hib", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "4 months"},
            {"id": "who_polio_2", "name": "Polio (IPV / OPV — Dose 2)", "disease": "Poliomyelitis", "type": "IM / Oral", "category": "WHO Essential", "schedule_hint": "4 months"},
            {"id": "who_pcv_2", "name": "Pneumococcal (PCV — Dose 2)", "disease": "Pneumococcal disease", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "4 months"},
            {"id": "who_rota_2", "name": "Rotavirus (Dose 2)", "disease": "Rotavirus gastroenteritis", "type": "Oral Drops", "category": "WHO Essential", "schedule_hint": "4 months"}
        ]
    },
    {
        "id": "milestone_6m",
        "name": "6 Months (Primary Series 3 · WHO)",
        "target_days": 180,
        "months": 6,
        "badge_color": "teal",
        "description": "Primary infant immunisation series — Dose 3",
        "vaccines": [
            {"id": "who_penta_3", "name": "DTP-HepB-Hib (Dose 3)", "disease": "Diphtheria, Tetanus, Pertussis, HepB, Hib", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "6 months"},
            {"id": "who_polio_3", "name": "Polio (IPV / OPV — Dose 3)", "disease": "Poliomyelitis", "type": "IM / Oral", "category": "WHO Essential", "schedule_hint": "6 months"},
            {"id": "who_pcv_3", "name": "Pneumococcal (PCV — Dose 3)", "disease": "Pneumococcal disease", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "6 months"}
        ]
    },
    {
        "id": "milestone_12m",
        "name": "9–12 Months (Measles / MMR 1 · WHO)",
        "target_days": 365,
        "months": 12,
        "badge_color": "amber",
        "description": "First Measles / MMR protection (9–12 months per local guidelines)",
        "vaccines": [
            {"id": "who_mmr_1", "name": "Measles / MMR (Dose 1)", "disease": "Measles, Mumps, Rubella", "type": "Subcutaneous / IM", "category": "WHO Essential", "schedule_hint": "9 to 12 months"}
        ]
    },
    {
        "id": "milestone_18m",
        "name": "15–18 Months (Boosters · WHO)",
        "target_days": 540,
        "months": 18,
        "badge_color": "rose",
        "description": "Second-year toddler boosters",
        "vaccines": [
            {"id": "who_mmr_2", "name": "Measles / MMR (Dose 2)", "disease": "Measles, Mumps, Rubella booster", "type": "Subcutaneous / IM", "category": "WHO Essential", "schedule_hint": "15 to 18 months"},
            {"id": "who_dtp_b", "name": "DTP Booster", "disease": "Diphtheria, Tetanus, Pertussis booster", "type": "IM Injection", "category": "WHO Essential", "schedule_hint": "15 to 23 months"}
        ]
    },
]

CUSTOM_ONLY_MILESTONES = [
    {"id": "milestone_birth", "name": "0–1 Month (Custom)", "target_days": 1, "months": 0, "badge_color": "emerald", "description": "Add birth / newborn vaccines from your pediatrician's card", "vaccines": []},
    {"id": "milestone_2m", "name": "2–3 Months (Custom)", "target_days": 60, "months": 2, "badge_color": "purple", "description": "Add 2–3 month vaccines from your local schedule", "vaccines": []},
    {"id": "milestone_4m", "name": "4–6 Months (Custom)", "target_days": 120, "months": 4, "badge_color": "blue", "description": "Add 4–6 month vaccines from your local schedule", "vaccines": []},
    {"id": "milestone_12m", "name": "12 Months (Custom)", "target_days": 365, "months": 12, "badge_color": "amber", "description": "Add 1-year vaccines from your local schedule", "vaccines": []},
    {"id": "milestone_18m", "name": "15–24 Months (Custom)", "target_days": 540, "months": 18, "badge_color": "rose", "description": "Add toddler booster vaccines from your local schedule", "vaccines": []},
]


def get_milestones_for_country(country_code: str, vn_milestones: list) -> list:
    code = str(country_code or "vn_moh").strip().lower()
    if code == "us_cdc":
        return US_CDC_MILESTONES
    if code == "uk_nhs":
        return UK_NHS_MILESTONES
    if code == "who_global":
        return WHO_GLOBAL_MILESTONES
    if code == "custom_only":
        return CUSTOM_ONLY_MILESTONES
    return vn_milestones
