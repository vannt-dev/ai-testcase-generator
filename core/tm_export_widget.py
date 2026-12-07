"""The "Export for a test management tool" picker and download button, on the Generator and History pages."""

from core.tm_exporters import EXPORT_FORMATS, export_for_tool

HELP = (
    "A CSV file in the import format of the chosen tool, one step per step: TestRail "
    "(Test Case (Steps) template, test cases use multiple rows, Title starts a case), Xray "
    "(Test Case Importer, Manual tests grouped by Issue Id), Zephyr Scale (Test Script "
    "(Steps) fields) or Qase (its current V2 CSV format: import as Qase.io). The tool's "
    "import wizard maps the columns."
)


def render_tm_export(column, result: dict, file_stem: str, disabled: bool, key: str) -> None:
    """A tool picker and its download button, in `column` (a Streamlit column or container)."""
    tool = column.selectbox(
        "Export for a test management tool",
        list(EXPORT_FORMATS),
        format_func=lambda item: EXPORT_FORMATS[item][0],
        key=f"{key}_tool",
        help=HELP,
    )
    data, file_name, mime = export_for_tool(tool, result, file_stem)
    column.download_button(
        f"⬇️ Download {EXPORT_FORMATS[tool][0]}",
        data=data,
        file_name=file_name,
        mime=mime,
        disabled=disabled,
        key=f"{key}_download",
    )
