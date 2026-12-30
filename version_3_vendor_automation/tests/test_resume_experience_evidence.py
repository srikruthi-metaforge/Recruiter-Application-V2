"""Resume experience must be written in the resume or the vendor's email, not worked out from job dates."""
from vendor_sourcing.replies.resume_parsing.parser import _EXPERIENCE_RX
from vendor_sourcing.replies.stage4_resume_parser import experience_supported


def test_written_values_are_supported():
    assert experience_supported(4.0, "Technical professional with 4+ years of combined experience", "")
    assert experience_supported(9.33, "Engineer with 9 years and 4 months of experience", "")
    assert experience_supported(8.0, "Associate Technical Lead | 8 Years of Experience", "")
    assert experience_supported(None, "", "")


def test_value_from_job_dates_only_is_not_supported():
    resume = "Engineer at a contract with 3.4 years of experience. 3 years of experience in semiconductors."
    assert not experience_supported(5.0, resume, "")


def test_vendor_table_number_supports_value():
    assert experience_supported(5.0, "", "Name | Total Exp | CTC\nA B | 5 | 10 LPA")
    assert not experience_supported(5.0, "", "Notice period 5 days")


def test_backup_parser_reads_more_ways_of_writing_experience():
    for text, years in (("4+ years of combined experience", "4"), ("9 Years 4 Months Experience", "9"),
                        ("Total experience: 6 yrs", "6"), ("5 years of IT Experience", "5")):
        m = _EXPERIENCE_RX.search(text)
        assert m and (m.group(1) or m.group(2)) == years, text
