# Lab Grading Pipeline

LabGrading Pipeline is a Streamlit application for generating and running an
automated grading rubric for React Native / Expo mobile-development laboratory
submissions.

The application uses Google Gemini to compare each student's public GitHub
repository with a reference answer project. It also inspects README content,
source files, Git commit history, and output screenshots before producing a
100-mark result.

## Features

- Generate a grading rubric from a local reference project
- Optionally attach a laboratory sheet PDF to rubric generation
- Allocate README and Git-commit marks and distribute the remaining marks
- Review and edit generated rubric criteria in the browser
- Upload students and repository URLs from CSV or Excel
- Clone and evaluate public GitHub repositories
- Detect default Expo boilerplate READMEs
- Detect bulk-dump or suspicious Git commit history
- Find and analyze screenshots from output/demo/screenshot folders
- Rotate between Gemini API keys and fallback models
- Retry temporary API failures and avoid re-grading completed students
- Export a single results file as CSV or Excel
- Save API keys locally in `.env`

## Project Structure

```text
LabGrading Pipeline/
|-- app.py                 Streamlit user interface and batch workflow
|-- evaluator.py           Repository extraction, Gemini calls, and evaluation
|-- rubric.json            Saved/generated rubric
|-- requirements.txt       Python dependencies
|-- .env                   Local Gemini API-key configuration
|-- supliments.txt         Optional instructor notes and local reference paths
|-- student_submissions/   Temporary cloned repositories (created at runtime)
|-- final_grades.csv       Generated result file (created at runtime)
|-- README.md              Project documentation
```

Some paths and credential-like files are currently present locally as instructor
data or configuration. Do not commit API keys or private student submissions.

## Technology Stack

- Python 3.10 or newer
- Streamlit
- pandas
- openpyxl
- Pillow
- Google Gemini Python SDK (`google-genai`)
- Git command-line client

## How the Pipeline Works

1. The instructor provides a local reference answer project.
2. The application extracts relevant JavaScript, TypeScript, JSON, and README files.
3. Gemini produces rubric criteria totaling exactly 100 marks.
4. The instructor may review and edit the rubric.
5. The instructor uploads a CSV or Excel student list.
6. Each public repository is checked and cloned temporarily.
7. The application extracts source code, README content, Git history, and
   screenshots.
8. Gemini evaluates the submission against the rubric.
9. Marks are recalculated in Python from the individual criterion scores.
10. Results are appended or updated in `final_grades.csv`.
11. The user can export results or clear them for a new grading run.

## Installation

### 1. Install prerequisites

Install:

- Python 3.10 or newer
- Git
- A Google Gemini API key or multiple API keys

Verify Git and Python:

```powershell
python --version
git --version
```

### 2. Create a virtual environment

Open PowerShell in the project directory:

```powershell
cd "C:\Users\Pasindu Pahasara\Desktop\LabGrading Pipeline"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell prevents the virtual-environment activation script from running,
allow scripts for the current process:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Gemini API Configuration

The application accepts API keys through the Streamlit sidebar or from `.env`.
One key per line is valid:

```text
AIzaSyKey1
AIzaSyKey2
AIzaSyKey3
```

Commas are also accepted. The "Remember API Keys" button saves them in `.env`
using this format:

```text
GEMINI_API_KEYS=key1,key2,key3
```

Security recommendations:

- Never commit `.env` or paste API keys into student-facing screenshots.
- Revoke keys that were shared or committed accidentally.
- Rotate keys periodically.
- Use separate keys for development and production where possible.
- If the project is tracked by Git, ensure `.env` is excluded.

The fallback logic retires keys or key/model pairs when it detects invalid
keys, unsupported models, or daily quota limits. Temporary 503 and 429 responses
trigger retries, key/model rotation, and exponential backoff.

## Running the Application

Start Streamlit from the project directory:

```powershell
streamlit run app.py
```

Streamlit normally opens the application at:

```text
http://localhost:8501
```

## Using the Application

### Tab 1: Rubric Generator

1. Enter one or more Gemini API keys in the sidebar.
2. Select a Gemini model.
3. Open **1. Rubric Generator**.
4. Enter or browse to the complete local path of the reference answer project.
5. Optionally upload a laboratory sheet PDF.
6. Set the marks allocated to README quality and Git discipline.
7. The remaining marks are allocated to app features and code quality.
8. Select **Generate Rubric with Gemini**.

The generated rubric is saved to `rubric.json`. It can be edited in the
interactive table and saved again.

The configured rubric is a 100-mark scoring plan. Individual criteria should
therefore satisfy these constraints:

- Total `max_marks` must equal 100
- Criterion IDs must be unique
- Every criterion must contain an ID, category, criteria description, and mark
- README and Git criteria should use stable IDs if exports will be reused

### Tab 2: Batch Evaluator

1. Upload a CSV or `.xlsx` student list.
2. Select the column containing the student index or ID.
3. Select the column containing the public GitHub repository URL.
4. Enable Resume Mode to skip students already recorded as successful in
   `final_grades.csv`.
5. Select **Start Auto-Evaluation**.

Example CSV:

```csv
Student Name,Index No,Repository Link
Example Student,PS/2022/001,https://github.com/example-user/example-lab.git
```

The displayed column names are user-selectable, so the exact header names do not
have to match a predefined format.

### Tab 3: Results and Export

The results tab provides:

- Total number of evaluated students
- Average mark
- README status analytics
- Git-discipline analytics
- The complete result table
- CSV download
- Excel download
- A control to clear saved results

## Batch Configuration

The sidebar supports:

| Setting | Purpose |
|---|---|
| Gemini API Keys | Adds keys for quota fallback and key rotation |
| Primary Gemini Model | Chooses the first model attempted |
| Auto-delete cloned repos | Removes cloned repositories after grading |
| Delay between students | Helps reduce API and network pressure |
| Auto-retry passes | Retries temporary failures after a 60-second cooldown |

## Result Schema

`final_grades.csv` contains these core columns:

| Column | Description |
|---|---|
| Index No | Student index or ID |
| Repo URL | Repository URL from the upload |
| Status | `Graded`, `Failed`, `Clone Failed`, or an API error state |
| Total Marks | Sum of awarded criterion scores |
| README Status | Updated, default Expo boilerplate, missing, or unknown |
| Git Discipline | Genuine incremental, bulk dump, suspicious/fake, or unknown |
| Feedback | Short evaluation summary |
| Breakdown | JSON-formatted score and pass status for each rubric criterion |

Additional columns are generated from the rubric, for example:

```text
R1 (15)
R_README (10)
R_GIT (15)
```

## Evaluation Details

### Source extraction

The evaluator scans the project and includes:

- `.js`
- `.jsx`
- `.ts`
- `.tsx`
- `package.json`
- `app.json`

It skips directories such as `node_modules`, `.git`, `.expo`, `android`, `ios`,
`dist`, `build`, `__pycache__`, and IDE folders. Extracted source is limited to
approximately 45,000 characters to control prompt size.

### README detection

The evaluator:

1. Checks the repository root for README text
2. Searches nested folders to a shallow depth
3. Sends the README content to Gemini
4. Flags missing or boilerplate-only README files

### Git analysis

Git analysis reads:

- Total commit count
- Recent commit timestamps
- Commit messages
- Short-stat change summaries

Gemini is instructed to penalize bulk dumps and fake or padding commits while
rewarding meaningful incremental work.

### Screenshot detection

The evaluator finds PNG, JPG, JPEG, and WebP files inside folders whose names
contain:

- `output`
- `screen`
- `screenshot`
- `demo`

Up to three images are resized and sent to Gemini for visual verification.

### Repository access

Repositories must be:

- A valid HTTP or HTTPS URL
- Publicly accessible
- Cloneable with Git
- Available within the configured 60-second clone timeout

Private repositories cannot be evaluated by this pipeline unless their network
and Git access are configured externally.

## Retry and Resume Behavior

When an evaluation fails due to a temporary API problem:

1. The student is recorded in `final_grades.csv` with an API error status.
2. The student is added to a retry queue.
3. Additional retry passes run after a 60-second cooldown.
4. After the configured passes, the student can be retried on a later run.

Resume Mode removes previously successful entries from the queue. Students with
API-error statuses remain eligible for retry.

If all API key/model pairs reach an exhausted state, the application stops the
batch and asks the instructor to add another key or resume later.

## Data and Privacy

The pipeline downloads source code into `student_submissions/` for analysis.
Temporary repositories are deleted after evaluation when **Auto-delete cloned
repos** is enabled.

Do not submit:

- API keys
- Private repository credentials
- Student personal data that is not required for grading
- Confidential or licensed material

Gemini receives portions of the reference project, student source code, README,
Git history, and screenshots. Use a Gemini service and account plan that is
acceptable for the institution's data and privacy policies.

## Troubleshooting

### `streamlit` is not recognized

Activate the virtual environment, then rerun:

```powershell
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

### Git is not recognized

Install Git for Windows and reopen PowerShell so the updated `PATH` is loaded.

### `rubric.json` could not be loaded

Delete or repair the file if it contains invalid JSON. The application will treat
the rubric as empty when the file is missing or empty.

### Repository status says Private or Not Found

Check that:

- The URL is public
- The URL begins with `http://` or `https://`
- The repository spelling is correct
- GitHub and the local network connection are available

### Clone Failed

The repository may be too slow or unavailable. Check the URL and retry. The
application applies a 60-second clone timeout.

### API key invalid

Enter a new valid Gemini API key in the sidebar and select **Remember API Keys**.
The application's in-memory exhausted-key list is cleared when the keys are
saved.

### HTTP 503 or 429

The service is temporarily overloaded or rate-limited. The application retries
with key/model rotation and cooldowns. Increase the delay between students if
rate limiting continues.

### Excel upload fails

Confirm that `openpyxl` is installed:

```powershell
python -m pip install openpyxl
```

## Limitations

- Evaluation quality depends on the completeness and accuracy of the reference project and rubric.
- Gemini can make incorrect visual or code assessments.
- Large repositories are truncated to the configured source and README limits.
- Private repositories are not automatically supported.
- Git analysis is based on the cloned branch and the local history returned by Git.
- API availability and quota are controlled by the Gemini account.
- Automated scores should be reviewed by an instructor before official release.
- The model name list may require updates if Gemini model identifiers change.

## Security Checklist

Before sharing or publishing this project:

- Revoke and remove real API keys from `.env`
- Remove `supliments.txt` or replace it with generic documentation
- Remove real student indexes and repository links from test files
- Remove `final_grades.csv`
- Remove cloned repositories
- Add `.env`, result files, submission folders, virtual environments, and cache
  directories to the repository's ignore rules

## License

No license has been declared in this project. Add a license before public
distribution if a reuse policy is intended.
