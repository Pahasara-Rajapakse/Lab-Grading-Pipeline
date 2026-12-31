import os
import json
import time
import io
import pandas as pd
import streamlit as st
from evaluator import (
    generate_rubric_from_answer,
    evaluate_student_repo,
    AllKeysExhaustedError,
    reset_exhausted_keys
)

st.set_page_config(page_title="Mobile Dev Lab Auto-Grader", page_icon="📱", layout="wide")
st.title("📱 Mobile App Dev — Automated Lab Evaluation Pipeline")

ENV_FILE = ".env"
RESULTS_FILE = "final_grades.csv"


def parse_api_keys(raw_text: str) -> list[str]:
    """Accepts keys separated by newlines or commas."""
    tokens = raw_text.replace(",", "\n").splitlines()
    return [k.strip() for k in tokens if k.strip()]


def load_saved_api_keys() -> str:
    """Loads newline-separated API keys from .env."""
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("GEMINI_API_KEYS="):
                    raw = line.strip().split("=", 1)[1].strip().strip('"').strip("'")
                    return "\n".join(parse_api_keys(raw))
    return ""


def save_api_keys(raw_text: str):
    """Saves comma-separated API keys to .env."""
    keys = parse_api_keys(raw_text)
    with open(ENV_FILE, "w", encoding="utf-8") as f:
        f.write(f"GEMINI_API_KEYS={','.join(keys)}\n")


def safe_read_results(filepath: str) -> pd.DataFrame:
    """Safely reads results CSV without crashing on empty files."""
    if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
        try:
            return pd.read_csv(filepath)
        except pd.errors.EmptyDataError:
            return pd.DataFrame()
    return pd.DataFrame()


def save_student_result(filepath: str, res: dict):
    """Appends or updates a student's row in final_grades.csv."""
    res_df = pd.DataFrame([res])
    existing = safe_read_results(filepath)
    if not existing.empty and "Index No" in existing.columns:
        existing = existing[existing["Index No"].astype(str) != str(res["Index No"])]
        combined = pd.concat([existing, res_df], ignore_index=True)
    else:
        combined = res_df
    combined.to_csv(filepath, index=False)


# --- SIDEBAR CONFIG ---
with st.sidebar:
    st.header("⚙️ Configuration")
    saved_keys_text = load_saved_api_keys()
    api_keys_input = st.text_area(
        "Gemini API Keys (1 per line)",
        value=saved_keys_text,
        height=110,
        placeholder="AIzaSyKey1...\nAIzaSyKey2...\nAIzaSyKey3..."
    )
    api_keys = parse_api_keys(api_keys_input)
    st.caption(f"🔑 Loaded **{len(api_keys)}** API key(s)")

    if st.button("💾 Remember API Keys"):
        if api_keys:
            save_api_keys(api_keys_input)
            reset_exhausted_keys()
            st.success(f"Saved {len(api_keys)} key(s) to `.env`!")
        else:
            st.warning("Enter at least one key first.")

    model_name = st.selectbox(
        "Primary Gemini Model",
        ["gemini-3.8-flash", "gemini-4-hydrogen"],
        index=0
    )
    cleanup_repos = st.checkbox("Auto-delete cloned repos after grading", value=True)
    delay_sec = st.slider("Delay between students (sec)", 0, 10, 2, help="Helps avoid API rate limits")
    auto_retry_passes = st.number_input(
        "Auto-retry passes for 503 failures",
        min_value=0, max_value=5, value=2,
        help="Automatically retries students that hit temporary 503 spikes after a 60s cooldown."
    )
    st.divider()
    st.caption("Checks: Code Logic • Default Expo README • Genuine Git Commits • Output Screenshots")

# Load existing rubric if saved
if "rubric" not in st.session_state:
    if os.path.exists("rubric.json") and os.path.getsize("rubric.json") > 0:
        with open("rubric.json", "r", encoding="utf-8") as f:
            st.session_state.rubric = json.load(f)
    else:
        st.session_state.rubric = []

tab1, tab2, tab3 = st.tabs(["1️⃣ Rubric Generator", "2️⃣ Batch Evaluator", "3️⃣ Results & Export"])

# ==========================================
# TAB 1: RUBRIC GENERATOR
# ==========================================
with tab1:
    st.subheader("Generate Grading Rubric from Answer Project")
    col1, col2 = st.columns(2)
    with col1:
        answer_path = st.text_input(
            "Local Path to Answer Project Folder",
            placeholder=r"C:\Users\Pasindu\Desktop\Lab03_Answer"
        )
        lab_pdf = st.file_uploader("Lab Sheet PDF (Optional)", type=["pdf"])
    with col2:
        readme_marks = st.number_input("Marks for README.md Quality", min_value=0, max_value=30, value=10)
        git_marks = st.number_input("Marks for Genuine Git Commits", min_value=0, max_value=40, value=15)
        st.info(f"Remaining **{100 - readme_marks - git_marks} marks** will be auto-allocated to App Features & Code.")

    if st.button("✨ Generate Rubric with Gemini", type="primary"):
        if not api_keys:
            st.error("Please enter at least one Gemini API Key in the sidebar.")
        elif not answer_path or not os.path.isdir(answer_path):
            st.error("Please provide a valid local folder path for the Answer Project.")
        else:
            rubric_status = st.empty()
            with st.spinner("Analyzing Answer Project and generating rubric..."):
                try:
                    pdf_bytes = lab_pdf.read() if lab_pdf else None
                    rubric = generate_rubric_from_answer(
                        api_keys=api_keys,
                        answer_folder=answer_path,
                        model_name=model_name,
                        lab_sheet_bytes=pdf_bytes,
                        readme_marks=readme_marks,
                        git_marks=git_marks,
                        status_callback=lambda msg: rubric_status.warning(msg)
                    )
                    st.session_state.rubric = rubric
                    with open("rubric.json", "w", encoding="utf-8") as f:
                        json.dump(rubric, f, indent=2)
                    rubric_status.empty()
                    st.success("Rubric generated and saved to `rubric.json`!")
                except AllKeysExhaustedError as e:
                    st.error(f"🛑 {e}")
                except Exception as e:
                    st.error(f"Error generating rubric: {e}")

    if st.session_state.rubric:
        st.divider()
        st.subheader("Review & Edit Rubric (Interactive)")
        rubric_df = pd.DataFrame(st.session_state.rubric)
        edited_df = st.data_editor(rubric_df, num_rows="dynamic", width="stretch")
        total_m = edited_df["max_marks"].sum() if "max_marks" in edited_df.columns else 0
        st.metric("Total Rubric Marks", f"{total_m} / 100")

        if st.button("💾 Save Edited Rubric"):
            updated_rubric = edited_df.to_dict(orient="records")
            st.session_state.rubric = updated_rubric
            with open("rubric.json", "w", encoding="utf-8") as f:
                json.dump(updated_rubric, f, indent=2)
            st.success("Updated rubric saved!")

# ==========================================
# TAB 2: BATCH EVALUATOR
# ==========================================
with tab2:
    st.subheader("Batch Evaluate Student GitHub Repositories")
    uploaded_file = st.file_uploader("Upload Student List (CSV or Excel)", type=["csv", "xlsx"])

    if uploaded_file:
        df_students = pd.read_csv(uploaded_file) if uploaded_file.name.endswith(".csv") else pd.read_excel(uploaded_file)
        st.dataframe(df_students.head(5), width="stretch")

        c1, c2 = st.columns(2)
        with c1:
            index_col = st.selectbox("Select Student Index / ID Column", df_students.columns)
        with c2:
            url_col = st.selectbox("Select GitHub Repo URL Column", df_students.columns)

        resume_mode = st.checkbox("Resume Mode (Skip students already graded in final_grades.csv)", value=True)

        if st.button("🚀 Start Auto-Evaluation", type="primary"):
            if not api_keys:
                st.error("Please enter at least one Gemini API Key in the sidebar.")
            elif not st.session_state.rubric:
                st.error("Please generate or load a rubric in Tab 1 first.")
            else:
                already_done = set()
                if resume_mode:
                    prev_df = safe_read_results(RESULTS_FILE)
                    if not prev_df.empty and "Index No" in prev_df.columns:
                        completed = prev_df[~prev_df["Status"].astype(str).str.startswith("API Error")]
                        already_done = set(completed["Index No"].astype(str).tolist())

                progress_bar = st.progress(0)
                status_box = st.empty()
                live_table = st.empty()

                queue = [
                    (str(row[index_col]).strip(), str(row[url_col]).strip())
                    for _, row in df_students.iterrows()
                    if str(row[index_col]).strip() not in already_done
                ]

                if not queue:
                    status_box.success("✅ All students in this file are already graded!")
                else:
                    for pass_num in range(auto_retry_passes + 1):
                        failed_this_pass = []
                        total_in_pass = len(queue)
                        pass_label = "Main Pass" if pass_num == 0 else f"Auto-Retry Pass {pass_num}/{auto_retry_passes}"

                        for i, (s_id, s_url) in enumerate(queue):
                            status_box.info(f"🔄 [{pass_label}] Grading **{s_id}** ({i + 1}/{total_in_pass})...")
                            try:
                                res = evaluate_student_repo(
                                    api_keys=api_keys,
                                    index_no=s_id,
                                    repo_url=s_url,
                                    rubric=st.session_state.rubric,
                                    model_name=model_name,
                                    cleanup=cleanup_repos,
                                    status_callback=lambda msg, sid=s_id: status_box.warning(f"**{sid}**: {msg}")
                                )
                                save_student_result(RESULTS_FILE, res)

                            except AllKeysExhaustedError as e:
                                status_box.error(
                                    f"🛑 {e} All completed grades are safely saved in `{RESULTS_FILE}`."
                                )
                                st.stop()

                            except Exception as e:
                                failed_this_pass.append((s_id, s_url))
                                status_box.error(f"⚠️ **{s_id}** hit an error ({e}). Queued for auto-retry.")
                                save_student_result(RESULTS_FILE, {
                                    "Index No": s_id,
                                    "Total Marks": 0,
                                    "Repo URL": s_url,
                                    "Status": "API Error (Pending Retry)",
                                    "README Status": "N/A",
                                    "Git Discipline": "N/A",
                                    "Feedback": str(e)[:200],
                                    "Breakdown": "{}"
                                })

                            current_df = safe_read_results(RESULTS_FILE)
                            if not current_df.empty:
                                live_table.dataframe(current_df.tail(10), width="stretch")
                            progress_bar.progress((i + 1) / total_in_pass)
                            time.sleep(delay_sec)

                        if not failed_this_pass:
                            status_box.success("🎉 All students evaluated successfully! Check Tab 3 to download results.")
                            break

                        queue = failed_this_pass
                        if pass_num < auto_retry_passes:
                            status_box.warning(
                                f"⏳ {len(queue)} student(s) hit temporary errors. Cooling down 60s before Auto-Retry Pass {pass_num + 1}..."
                            )
                            time.sleep(60)
                        else:
                            status_box.warning(
                                f"⚠️ Finished with {len(queue)} student(s) still failing. Click Start Auto-Evaluation later with Resume Mode ON to retry only those."
                            )

# ==========================================
# TAB 3: RESULTS & EXPORT
# ==========================================
with tab3:
    st.subheader("Evaluation Results & Analytics")
    res_df = safe_read_results(RESULTS_FILE)
    if not res_df.empty:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Total Evaluated", len(res_df))
        m2.metric("Average Marks", f"{res_df['Total Marks'].mean():.1f}")
        m3.metric("Default/Missing README", len(res_df[res_df["README Status"] != "Updated"]))
        m4.metric("Fake/Bulk Git Commits", len(res_df[res_df["Git Discipline"] != "Genuine Incremental"]))

        st.dataframe(res_df, width="stretch")

        col_dl1, col_dl2, col_dl3 = st.columns([1, 1, 2])
        with col_dl1:
            st.download_button(
                "📥 Download CSV",
                data=res_df.to_csv(index=False).encode("utf-8"),
                file_name="final_lab_grades.csv",
                mime="text/csv"
            )
        with col_dl2:
            excel_buf = io.BytesIO()
            res_df.to_excel(excel_buf, index=False, engine="openpyxl")
            st.download_button(
                "📊 Download Excel (.xlsx)",
                data=excel_buf.getvalue(),
                file_name="final_lab_grades.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        with col_dl3:
            if st.button("🗑️ Clear Saved Results (Start Fresh)"):
                if os.path.exists(RESULTS_FILE):
                    os.remove(RESULTS_FILE)
                st.rerun()
    else:
        st.info("No results yet. Run the Batch Evaluator in Tab 2 first.")