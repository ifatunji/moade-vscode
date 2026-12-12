# Python API Integration with Moade

Moade integrates with Python-based academic API clients to provide comprehensive research capabilities within VS Code.

## Architecture Overview

```
┌─────────────────┐         ┌──────────────────┐         ┌─────────────────┐
│  Moade          │  calls  │  *-client.js     │  spawns │   *.py Package  │
│  (VS Code Ext)  │────────>│  (JS wrapper)    │────────>│   (Python)      │
└─────────────────┘         └──────────────────┘         └─────────────────┘
```

### Integration Strategy: Bundled Python Clients + Subprocess Pattern

All Python APIs follow the same integration pattern:

1. **Bundled Python Clients** - Self-contained Python modules and packages live directly in `scripts/` inside this repository and ship inside the packaged `.vsix`.
2. **Client Wrapper** - JavaScript wrapper in `src/*-client.js` provides the interface
3. **Subprocess Execution** - Node.js spawns Python to execute API calls
4. **JSON Communication** - Results are returned as JSON for easy integration

### Benefits

- **Separation of Concerns**: Python APIs remain independent
- **No Code Duplication**: Single source of truth for API logic
- **Easy Updates**: Update Python without modifying Moade
- **Language-Appropriate**: Use Python for complex API logic, JS for UI

---

## Integrated APIs

### 1. Zotero API (`zot.py`)
**Purpose**: Reference management, PDF analysis, notes export

**Location**: `scripts/zot.py` and `scripts/zotero/`. Unlike the
other clients, Zotero is a package rather than a single file: `zot.py` is the
CLI entry point and locates the `zotero/` package beside it.

**Client**: `src/zot-client.js`

**Key Features**:
- Search library and full-text content
- Manage items, attachments, collections
- AI-powered PDF analysis
- Export notes as Markdown

**See**: [ZOT_INTEGRATION.md](./ZOT_INTEGRATION.md)

---

### 2. Inciteful API (`inciteful/`)
**Purpose**: Citation network analysis, literature mapping

**Location**: `scripts/inciteful/` (with shared helpers `scripts/shared_http.py` and `scripts/shared_pdf/`).

**Clients**: `src/inciteful-client.js` is a thin subprocess adapter;
`src/inciteful.js` contains only VS Code interaction and result presentation.
Provider API endpoints, graph SQL, response normalization, retry behavior, and
exports remain in the canonical Python package.

**Authentication**: None. The public Inciteful service does not use an API key.

**Key Features**:
- Find similar papers by citation patterns
- Identify important papers by PageRank
- Search within citation networks
- Find citation paths between papers
- Export BibTeX/RIS
- Run SQL queries on citation graphs

**Configuration**:
```json
{
  "moade.inciteful.scriptPath": "/path/to/meta/clients/inciteful"
}
```

Leave the setting empty to use the bundled package. For compatibility, the
setting also accepts the package's `__init__.py`, any file inside the canonical
`inciteful/` package, or a genuinely flat `inciteful.py` module. A flat module
remains valid even when its containing directory is another Python package.

**Example Usage**:
```javascript
const inciteful = require("./src/inciteful-client");

// Search papers
const papers = await inciteful.searchPapers("racial capitalism", 10);

// Get similar papers
const similar = await inciteful.getSimilarPapers(papers[0].id, 20);

// Find citation path
const path = await inciteful.findConnector(fromPaperId, toPaperId, 2);

// Export to BibTeX
const bibtex = await inciteful.exportBibtex([paperId1, paperId2]);
```

#### Migration from the former mixed Inciteful/OpenAlex module

`src/inciteful.js` is now Inciteful-only. The command no longer hides an
Inciteful failure or empty result by silently querying OpenAlex, and the mixed
module's OpenAlex exports were removed. Use the dedicated client instead:

| Removed from `src/inciteful.js` | Replacement in `src/openalex-client.js` |
|---|---|
| `openAlexTitleSearch` | `titleSearch` |
| `openAlexSearch` | `search` |
| `openAlexAutocomplete` | `autocomplete` |
| `openAlexGetWork` | `getWork` |
| `openAlexGetWorks` | `getWorks` |
| `searchPapersCombined` | No implicit replacement; explicitly compose the two clients |

For an intentional fallback, call `inciteful.searchPapers(query, limit)` first,
then call `openalex.search(query, limit)` only when that returns no records.
OpenAlex returns its own response shape, so normalize it explicitly in the
calling feature rather than adding provider-specific fields back to the
Inciteful adapter.

---

### 3. OpenAlex API (`openalex.py`)
**Purpose**: Scholarly metadata search, author/institution lookup

**Location**: `scripts/openalex.py`

**Client**: `src/openalex-client.js`

**Key Features**:
- Full-text and title search
- Autocomplete for quick lookups
- Author and institution profiles
- Citation and reference tracking
- Advanced filtering by multiple criteria
- No authentication required (polite pool with mailto)

**Configuration**:
```json
{
  "moade.openalex.scriptPath": "/path/to/custom/openalex.py",
  "moade.openalex.mailto": "your.email@example.com"
}
```

**Example Usage**:
```javascript
const openalex = require("./src/openalex-client");

// Title search
const results = await openalex.titleSearch("state theory", 25);

// Get work details
const work = await openalex.getWork("W2741809807");

// Find citations
const citations = await openalex.getCitedBy(work.id, 50);

// Search authors
const authors = await openalex.searchAuthors("Collins Francis", 10);

// Filter works by criteria
const filtered = await openalex.filterWorks(
  { publication_year: "2020-2023", type: "article" },
  25, 1, "cited_by_count:desc"
);
```

---

### 4. NIH API (`nih` package)
**Purpose**: Grant search, publication tracking, dietary supplements info

**Location**: `scripts/nih/`

**Client**: `src/nih-client.js`

**Key Features**:
- **NIH RePORTER**:
  - Search projects by PI, organization, text, project numbers
  - Track publications
  - Filter by fiscal year, award amount, activity codes
  - Advanced text search in titles/abstracts/terms
- **ODS (Office of Dietary Supplements)**:
  - Fact sheets for vitamins/supplements
  - Consumer and health professional content
  - Search content chunks

**Configuration**:
```json
{
  "moade.nih.packagePath": "/path/to/custom/nih/"
}
```

**Example Usage**:
```javascript
const nih = require("./src/nih-client");

// Search projects by PI
const projects = await nih.searchByPIName("Collins", "Francis", [2024], 10);

// Search by organization
const stanford = await nih.searchByOrganization(
  "Stanford University",
  true,
  [2023, 2024],
  25
);

// Advanced text search
const cancer = await nih.searchByText(
  "cancer immunotherapy",
  "projecttitle",
  [2023, 2024],
  50
);

// Get dietary supplement fact sheet
const vitaminD = await nih.getFactSheet(
  "VitaminD",
  "Consumer",
  "HTML"
);

// Search ODS content
const chunks = await nih.searchChunks("vitamin C");
```

---

### 5. Internet Archive API (`arch.py`)
**Purpose**: Digital library search, web archive access, historical content

**Location**: `scripts/arch.py`

**Client**: `src/arch-client.js`

**Key Features**:
- **Metadata & Search**:
  - Search 40+ million items across collections
  - Advanced Lucene query syntax
  - Filter by collection, creator, subject, mediatype
  - Paginated results with sorting
- **File Operations**:
  - List and download files with glob patterns
  - Direct download URLs
  - File metadata and checksums
- **Wayback Machine**:
  - Check URL availability in web archives
  - Get snapshot URLs by timestamp
  - CDX server queries for capture data
  - 850+ billion web pages archived
- **Collections Access**:
  - Books, movies, audio, software, websites
  - Prelinger Archives, Open Library, NASA images
  - Historical documents and media

**Configuration**:
```json
{
  "moade.arch.scriptPath": "/path/to/custom/arch.py",
  "moade.arch.accessKey": "your-ia-s3-access-key",
  "moade.arch.secretKey": "your-ia-s3-secret-key"
}
```

**Example Usage**:
```javascript
const arch = require("./src/arch-client");

// Search collections
const prelinger = await arch.searchByCollection("prelinger", "movies", { rows: 20 });

// Get item metadata
const metadata = await arch.getMetadata("TripDown1905");
console.log(metadata.metadata.title);

// List files with pattern
const mp4Files = await arch.listFiles("TripDown1905", "*.mp4");

// Check Wayback Machine
const snapshot = await arch.waybackSnapshotUrl("https://www.whitehouse.gov", "20090120");

// CDX search for captures
const captures = await arch.cdxSearch("cnn.com", {
  matchType: "domain",
  limit: 100,
  collapse: "timestamp:6"  // One per month
});

// Advanced search
const results = await arch.search(
  "subject:history AND mediatype:texts",
  { sort: "downloads desc", rows: 50 }
);
```

---

### 6. Google Books API (`google_books.py`)
**Purpose**: Book discovery, metadata retrieval, ISBN lookup for academic research

**Location**: `scripts/google_books.py`

**Client**: `src/books-client.js`

**Key Features**:
- **Search Capabilities**:
  - Search by title, author, ISBN, subject, or publisher
  - Advanced multi-criteria search
  - General keyword search with special operators
  - Filter by ebook availability, publication date, etc.
- **ISBN Lookup**:
  - Support for ISBN-10 and ISBN-13
  - Quick metadata retrieval for citations
  - Automatic ISBN validation
- **Metadata Access**:
  - Detailed book information (title, subtitle, authors)
  - Publisher, publication date, page count
  - Categories, description, language
  - Preview and info links
  - Ebook availability checking
- **Pagination**:
  - Automatic pagination for large result sets
  - Iterator pattern for browsing books
  - Cursor-based navigation
- **Rate Limiting**:
  - Built-in 1 req/sec rate limiting
  - Respects Google Books API guidelines
  - Optional API key for higher limits

**Configuration**:
```json
{
  "moade.books.scriptPath": "/path/to/custom/google_books.py",
  "moade.books.apiKey": "your-google-books-api-key"
}
```

**Example Usage**:
```javascript
const books = require("./src/books-client");

// Search by title
const cleanCode = await books.searchByTitle("Clean Code", 5);

// ISBN lookup
const book = await books.searchByISBN("9780134494166");
if (book.items && book.items.length > 0) {
  const parsed = await books.parseVolumeInfo(book.items[0]);
  console.log(`${parsed.title} by ${parsed.authors.join(", ")}`);
}

// Search by author and subject
const bourdieu = await books.advancedSearch({
  author: "Bourdieu",
  subject: "sociology"
}, 10);

// General search
const pythonBooks = await books.searchVolumes("python programming", 20);

// Get volume details
const volume = await books.getVolume(volumeId, "full");
```

**VS Code Commands**:
- **Moade: Search Books (Google Books)** - Search and browse books
- **Moade: Lookup Book by ISBN** - Quick ISBN metadata lookup
- **Moade: Insert Book Citation** - Search and insert formatted citation

**Rate Limits**:
- Without API key: ~1,000 requests per day
- With API key: Higher limits (check Google Cloud Console)
- Per-second limit: 1 request per second (enforced by client)

**Best Practices**:
- Use specific search methods (ISBN, title+author) for precision
- Default to "lite" projection for faster responses
- Enable API key for reliable access
- Use context manager pattern in Python
- Handle GoogleBooksRateLimitError for rate limit issues

---

### 7. Grants.gov API (`grants_gov.py`)
**Purpose**: Federal funding opportunity discovery, deadline tracking, eligibility filtering

**Location**: `scripts/grants_gov.py`

**Client**: `src/grants-client.js`

**Key Features**:
- **Opportunity Discovery**:
  - Search federal grants across all agencies (NSF, DOE, DOD, USDA, etc.)
  - Keyword search with advanced filtering
  - Active opportunity tracking (currently posted grants)
  - Multi-criteria search combining filters
- **Agency Filtering**:
  - Search by specific federal agency
  - Compare opportunities across agencies
  - Agency-specific grant portfolios
- **Eligibility Filtering**:
  - Filter by applicant type (universities, nonprofits, state/local governments)
  - University-eligible grants (applicant type "99")
  - Nonprofit eligibility (501c3 organizations)
- **Deadline Tracking**:
  - Monitor upcoming grant deadlines
  - Sort by close date for urgent opportunities
  - Track application timelines
- **Funding Information**:
  - Award floor and ceiling amounts
  - Estimated number of awards
  - Funding categories (R&D, education, health, etc.)
- **Pagination & Export**:
  - Iterator pattern for bulk discovery
  - Export to CSV/JSON
  - Handle large result sets efficiently

**Complementary to NIH API**:
- **Grants.gov**: Prospective opportunities (find grants to apply for)
- **NIH API**: Retrospective awards (analyze funded projects)
- Use both for comprehensive grant intelligence

**Configuration**:
```json
{
  "moade.grants.scriptPath": "/path/to/custom/grants_gov.py",
  "moade.grants.apiKey": ""  // Optional, not required for public search
}
```

**Example Usage**:
```javascript
const grants = require("./src/grants-client");

// Search all opportunities
const results = await grants.searchOpportunities(
  "artificial intelligence",
  null,
  25
);

// NSF-specific grants
const nsf = await grants.searchByAgency("NSF", 20);

// University-eligible grants
const university = await grants.searchByApplicantType("99", 20);

// Active grants with deadlines
const active = await grants.searchActiveOpportunities(30);

// Multi-keyword search
const health = await grants.searchByKeywords(
  ["health", "disparities", "research"],
  25
);

// Parse opportunity details
if (results.data && results.data.length > 0) {
  const parsed = await grants.parseOpportunity(results.data[0]);
  console.log(`${parsed.opportunity_title}`);
  console.log(`Agency: ${parsed.agency}`);
  console.log(`Closes: ${parsed.close_date}`);
  console.log(`Award: $${parsed.award_floor} - $${parsed.award_ceiling}`);
}
```

**VS Code Commands**:
- **Moade: S -> Federal Grants** - Search all federal opportunities
- **Moade: S -> NSF Grants** - NSF-specific grant search
- **Moade: S -> University-Eligible Grants** - Filter by university eligibility
- **Moade: S -> Active Grants (Deadlines)** - Track upcoming deadlines

**API Details**:
- **Base URL**: `https://api.grants.gov/v1/api` (`POST /search2`)
- **Method**: POST requests with JSON body (different from most APIs)
- **Authentication**: Not required for public search (optional API key support)
- **Rate Limits**: 60 requests/min (enforced by client), 10,000/day
- **Pagination**: Offset-based, 1-100 results per page
- **Note**: `api.simpler.grants.gov` is **not** a drop-in replacement (`/search2`
  returns 404). Tracked as wontfix in `/next` `grants-gov-api-endpoint-check`.

**Request body** (client maps filters → search2 fields; see
[`scripts/grants_gov.py`](scripts/grants_gov.py)):
```json
{
  "keyword": "artificial intelligence",
  "agencies": "NSF",
  "eligibilities": "99",
  "oppStatuses": "posted",
  "rows": 25,
  "startRecordNum": 0
}
```

**Common Filter Codes**:
- **Agency Codes**: NSF, NASA, EPA, NEH, NEA (exact); parent aliases `NIH`,
  `HHS`, `DOE`, `DOD`, `USDA`, … expand via `coerce_agency_code` to
  prefix wildcards (`HHS-NIH*`, `DOE*`, …). Pipe-join: `NIH|NSF`.
- **Applicant Types**:
  - `"99"` = Universities
  - `"13"` = Nonprofits (501c3)
  - `"00"` = State governments
  - `"01"` = County governments
- **Funding Categories**:
  - `"RA"` = Research & Development
  - `"ED"` = Education
  - `"HL"` = Health
  - `"EN"` = Environment

**Best Practices**:
- Use specific agency codes and applicant types for precision
- Sort by close_date for deadline awareness
- Combine keywords with filters for targeted results
- Use iterator pattern for bulk discovery
- Export to CSV/JSON for analysis and sharing
- Monitor deadlines regularly (grants close quickly)
- Cross-reference with NIH API for funded project insights

**Complementary Workflow**:
1. **Find Opportunities** (Grants.gov): Search for open solicitations matching research interests
2. **Analyze Past Awards** (NIH API): Study similar funded projects to understand success patterns
3. **Identify Collaborators** (NIH + OpenAlex): Find researchers with relevant expertise and funding
4. **Prepare Proposal**: Apply insights from funded projects to strengthen proposal
5. **Track Deadlines** (Grants.gov): Monitor application timeline and submit on time

**Error Handling**:
```javascript
try {
  const results = await grants.searchOpportunities("query");
} catch (err) {
  if (err.message.includes("Rate limit")) {
    // Wait and retry
  } else if (err.message.includes("HTTP 429")) {
    // Rate limit exceeded
  }
}
```

**Resources**:
- [Grants.gov Search](https://www.grants.gov/search-grants.html)
- [API Documentation](https://www.grants.gov/web/grants/xml-extract.html)
- [Agency Codes](https://www.grants.gov/help/html/help/index.htm)
- [Full README](bundled under `scripts/`)

---

### 8. NSF API (`nsf_api.py`)
**Purpose**: Search NSF awards, track PIs and institutions, access project outcomes

**Location**: `scripts/nsf_api.py`

**Client**: `src/nsf-client.js`

**Key Features**:
- Search by PI, institution, keywords, date ranges
- Boolean operators (AND, OR, NOT) for complex queries
- Historical award data (1989+)
- Project outcomes retrieval (unique NSF feature)
- Custom field selection for efficiency
- Pagination iterator for bulk data

**Configuration**:
```json
{
  "moade.nsf.scriptPath": "/path/to/custom/nsf_api.py",
  "moade.nsf.rateLimit": 1.0
}
```

**Example Usage**:
```javascript
const nsf = require("./src/nsf-client");

// Search by PI
const awards = await nsf.searchByPI("Smith, John", 25);

// Search by institution
const uw = await nsf.searchByInstitution("University of Wisconsin", 25);

// Get project outcomes
const outcomes = await nsf.getProjectOutcomes("1945095");
```

**VS Code Commands**:
- **Moade: S -> NSF Awards** - Search NSF awards
- **Moade: S -> NSF Awards by PI** - Search by PI
- **Moade: S -> NSF Awards by Institution** - Search by institution

**Complementary Use**:
- **Grants.gov**: Find open NSF opportunities
- **NSF API**: Research historical NSF awards (this)
- **NIH API**: Compare with NIH funding patterns

**Resources**:
- [NSF API Documentation](https://resources.research.gov/common/webapi/awardapisearch-v1.htm)
- [Full README](bundled under `scripts/`)

---

### 9. Unified Grants Search (`unified-grants-client.js`)
**Purpose**: Search across NIH, NSF, and Grants.gov simultaneously with intelligent query translation and result merging

**Location**: `src/unified-grants-client.js` (orchestration layer)

**Clients Used**: `src/nih-client.js`, `src/nsf-client.js`, `src/grants-client.js`

**Key Features**:
- **Multi-Source Parallel Search**: Query all three APIs simultaneously using `Promise.all()`
- **Intelligent Query Translation**: Convert unified query format to each API's native format
  - NIH: POST with criteria dict
  - NSF: GET with URL params (including MM/DD/YYYY date format)
  - Grants.gov: POST with JSON filters
- **Result Normalization**: Standardize diverse API responses to common schema
- **Smart Merging Strategies**:
  - **Chronological**: Sort by date (most recent first) - default
  - **By Amount**: Sort by funding amount (highest first)
  - **Grouped**: Organize by source (Grants.gov → NIH → NSF)
  - **Interleaved**: Alternate results from each source
- **Deduplication**: Remove duplicate grants using title + institution signatures
- **Source Selection**: Enable/disable individual APIs per query
- **Graceful Degradation**: Continue if one API fails, report errors
- **Type Awareness**: Distinguish past awards (NIH/NSF) vs future opportunities (Grants.gov)

#### Three-Layer Architecture

```
┌─────────────────────────────────────────────────────────┐
│  UI Layer (unified-grants.js)                           │
│  • VS Code commands                                     │
│  • Quick Pick interface                                 │
│  • Result display                                       │
└──────────────────┬──────────────────────────────────────┘
                   │
┌──────────────────▼──────────────────────────────────────┐
│  Orchestration Layer (unified-grants-client.js)         │
│  • Query translation                                    │
│  • Parallel execution (Promise.all)                     │
│  • Result normalization                                 │
│  • Merging strategies                                   │
│  • Deduplication                                        │
└──────────────────┬──────────────────────────────────────┘
                   │
        ┌──────────┼──────────┐
        │          │          │
┌───────▼────┐ ┌──▼─────┐ ┌──▼──────────┐
│ NIH Client │ │ NSF    │ │ Grants.gov  │
│            │ │ Client │ │ Client      │
└────────────┘ └────────┘ └─────────────┘
```

#### Data Flow

1. **User Input**: Single query string or structured search parameters
2. **Query Translation**: Convert to NIH criteria dict, NSF URL params, and Grants.gov JSON filters
3. **Parallel Execution**: Execute all searches simultaneously using `Promise.all()`
4. **Normalization**: Convert each API's response to unified schema
5. **Deduplication**: Remove duplicate grants based on title + institution signature
6. **Merging**: Apply selected strategy (chronological, amount, grouped, interleaved)
7. **Display**: Present unified results with source attribution

#### Normalized Result Schema

```javascript
{
  id: "1945095",                        // Unique ID from source
  source: "NSF",                        // "NIH", "NSF", or "Grants.gov"
  type: "award",                        // "award" or "opportunity"
  title: "AI for Social Good",
  pi_name: "Smith, John",               // null for Grants.gov
  institution: "University of Wisconsin",
  amount: 500000,
  start_date: "2020-01-01",
  end_date: "2023-12-31",
  abstract: "This project explores...",
  agency: "NSF",
  _raw: { /* original API response */ }
}
```

#### Field Mapping

The unified schema maps fields from all three APIs:

| Unified Field | NIH                 | NSF                | Grants.gov         |
|---------------|---------------------|--------------------|--------------------|
| `id`          | `core_project_num`  | `id`               | `opportunityID`    |
| `title`       | `project_title`     | `title`            | `opportunityTitle` |
| `pi_name`     | `contact_pi_name`   | `pdPIName`         | null*              |
| `institution` | `organization_name` | `awardeeName`      | `agencyName`       |
| `amount`      | `award_amount`      | `fundsObligatedAmt`| `awardCeiling`     |
| `start_date`  | `project_start_date`| `startDate`        | `postDate`         |
| `end_date`    | `project_end_date`  | `expDate`          | `closeDate`        |
| `abstract`    | `abstract_text`     | `abstractText`     | `description`      |
| `agency`      | `"NIH"`             | `"NSF"`            | `agencyCode`       |

*Grants.gov doesn't include PI information in opportunity data since opportunities are prospective.

#### Query Translation

**Unified Query Format**:

```javascript
{
  keyword: "artificial intelligence",      // Free-text search
  pi_name: "Smith, John",                 // Principal Investigator
  institution: "University of Wisconsin",  // Institution name
  start_date_from: "2020-01-01",          // Start date range
  start_date_to: "2023-12-31",
  amount_min: 100000,                      // Funding amount range
  amount_max: 1000000,
  limit: 25                                // Results per source
}
```

**NIH (POST with criteria dict)**:
```javascript
{
  project_title: "artificial intelligence",
  contact_pi_name: "Smith, John",
  organization_name: "University of Wisconsin",
  project_start_date: { from: "2020-01-01", to: "2023-12-31" },
  award_amount_range: { min: 100000, max: 1000000 }
}
```

**NSF (GET with URL params)**:
```javascript
{
  keyword: "artificial intelligence",
  pdPIName: "Smith, John",
  awardeeName: "University of Wisconsin",
  startDateStart: "01/01/2020",  // Converted to MM/DD/YYYY
  startDateEnd: "12/31/2023",
  fundsObligatedAmtFrom: 100000,
  fundsObligatedAmtTo: 1000000,
  rpp: 25
}
```

**Grants.gov (POST with JSON filters)**:
```javascript
{
  keyword: "artificial intelligence",
  // Skip PI (not available in opportunity data)
  agencyName: "University of Wisconsin",
  postedDateFrom: "2020-01-01",
  postedDateTo: "2023-12-31",
  awardFloorFrom: 100000,
  awardCeilingTo: 1000000
}
```

**Smart Skip Logic**: When searching by PI, Grants.gov is automatically skipped since opportunities don't include PI information.

**Translation Example**:

Input unified query:
```javascript
{
  keyword: "climate change",
  pi_name: "Smith",
  start_date_from: "2020-01-01",
  amount_min: 100000
}
```

Translated queries:
- **NIH**: `{ project_title: "climate change", contact_pi_name: "Smith", project_start_date: { from: "2020-01-01" } }`
- **NSF**: `{ keyword: "climate change", pdPIName: "Smith", startDateStart: "01/01/2020", fundsObligatedAmtFrom: 100000 }`
- **Grants.gov**: Skipped (PI not available in opportunity data)

#### Merging Strategies

**Chronological (Default)**

Sorts by `start_date` descending (most recent first). Best for finding latest awards and opportunities.

```javascript
mergeStrategy: "chronological"
```

**By Amount**

Sorts by `amount` descending (highest funding first). Best for finding large grants.

```javascript
mergeStrategy: "amount"
```

**Grouped by Source**

Groups results by source: Grants.gov first (opportunities), then NIH, then NSF. Best for separating prospective opportunities from past awards.

```javascript
mergeStrategy: "grouped"
```

**Interleaved**

Alternates results from each source. Best for balanced representation of all sources.

```javascript
mergeStrategy: "interleaved"
```

#### Deduplication

The deduplication algorithm creates signatures based on normalized title and institution:

```javascript
signature = normalizedTitle + "|" + normalizedInstitution
```

Normalization:
- Convert to lowercase
- Remove punctuation
- Trim whitespace

**Strategy**: `keep-first` - First occurrence is kept, duplicates are removed.

#### Configuration

```json
{
  "moade.unifiedGrants.enableNIH": true,
  "moade.unifiedGrants.enableNSF": true,
  "moade.unifiedGrants.enableGrantsGov": true,
  "moade.unifiedGrants.mergeStrategy": "chronological",
  "moade.unifiedGrants.deduplication": true,
  "moade.unifiedGrants.timeout": 30000
}
```

**Options**:

- **`moade.unifiedGrants.enableNIH`** (boolean, default: `true`) — Enable NIH in unified grants search
- **`moade.unifiedGrants.enableNSF`** (boolean, default: `true`) — Enable NSF in unified grants search
- **`moade.unifiedGrants.enableGrantsGov`** (boolean, default: `true`) — Enable Grants.gov in unified grants search
- **`moade.unifiedGrants.mergeStrategy`** (string, default: `"chronological"`) — Options: `"chronological"`, `"amount"`, `"grouped"`, `"interleaved"`
- **`moade.unifiedGrants.deduplication`** (boolean, default: `true`) — Remove duplicate grants across sources
- **`moade.unifiedGrants.timeout`** (number, default: `30000`) — Timeout in milliseconds for each API search

#### VS Code Commands

- **Moade: S -> All Grants (NIH + NSF + Grants.gov)** — Unified search across all sources
- **Moade: S -> All Awards by PI (NIH + NSF)** — Search by PI (skips Grants.gov)
- **Moade: S -> All Grants by Institution** — Search by institution across all sources
- **Moade: Configure Unified Grants Search** — Toggle sources, change merge strategy

**S -> All Grants (NIH + NSF + Grants.gov)** — Search across all three sources simultaneously with keyword query.

Example:
1. Run command
2. Enter: "climate change"
3. View unified results with source attribution
4. Select result to view details or open on source website

**S -> All Awards by PI (NIH + NSF)** — Search for awards by Principal Investigator name. Automatically skips Grants.gov since opportunities don't include PI data.

Example:
1. Run command
2. Enter: "Smith, John" or "Smith"
3. View awards from NIH and NSF

**S -> All Grants by Institution** — Search across all sources by institution name.

Example:
1. Run command
2. Enter: "University of Wisconsin"
3. View awards and opportunities

**Configure Unified Grants Search** — Toggle NIH / NSF / Grants.gov sources, change merge strategy, toggle deduplication.

#### Programmatic Usage

**Quick Search**:
```javascript
const unified = require("./src/unified-grants-client");

const results = await unified.quickSearch("artificial intelligence", 25);
console.log(`Total: ${results.unified.length}`);
console.log(`NIH: ${results.bySource.NIH.count}`);
console.log(`NSF: ${results.bySource.NSF.count}`);
console.log(`Grants.gov: ${results.bySource["Grants.gov"].count}`);

for (const result of results.unified) {
  console.log(`${result.source}: ${result.title}`);
}
```

**Advanced Search**:
```javascript
const filtered = await unified.unifiedSearch(
  {
    keyword: "climate change",
    start_date_from: "2020-01-01",
    start_date_to: "2023-12-31",
    amount_min: 100000,
    limit: 20
  },
  {
    enableNIH: true,
    enableNSF: true,
    enableGrantsGov: false,
    mergeStrategy: "amount",
    deduplication: true,
    timeout: 30000
  }
);
```

**Search by PI** (automatically skips Grants.gov):
```javascript
const piAwards = await unified.searchByPI("Smith, John", 25);
```

**Search by Institution**:
```javascript
const instGrants = await unified.searchByInstitution("University of Wisconsin", 25);
```

#### Error Handling

The unified search uses **graceful degradation**:

1. Each API search is wrapped in try-catch
2. Failed searches return empty results with error message
3. Successful searches proceed normally
4. Results include error status for each source

**Example Response with Errors**:
```javascript
{
  unified: [...],  // Combined results from successful sources
  bySource: {
    NIH: { results: [...], error: null, count: 15 },
    NSF: { results: [], error: "NSF API timeout", count: 0 },
    "Grants.gov": { results: [...], error: null, count: 8 }
  },
  metadata: {
    query: { keyword: "AI" },
    timestamp: "2026-02-15T10:30:00Z",
    mergeStrategy: "chronological",
    deduplication: true
  }
}
```

#### Performance

**Parallel Execution**: All API searches execute in parallel using `Promise.all()`, minimizing total latency:

- **Sequential**: 30s (NIH) + 30s (NSF) + 30s (Grants.gov) = **90s total**
- **Parallel**: max(30s, 30s, 30s) = **~30s total**

**Rate Limiting**: Each API client maintains its own rate limiting:
- NIH: Follows NIH API rate limits
- NSF: 1 req/sec (conservative)
- Grants.gov: 60 req/min

The unified search respects all rate limits and does not increase load on any individual API.

**Timeouts**: Each API search has its own timeout (default: 30s). Timeout failures are caught and reported, allowing successful searches to complete.

#### Use Cases

1. **Research Grant Discovery** — Find all grants related to "artificial intelligence" from the past 3 years.

   Workflow:
   1. Run `Moade: S -> All Grants`
   2. Enter: "artificial intelligence"
   3. Review unified results (opportunities + awards)
   4. Filter by merge strategy: "chronological" or "amount"
   5. Select results to view details and abstracts

2. **PI Portfolio Analysis** — Analyze all awards for a specific principal investigator.

   Workflow:
   1. Run `Moade: S -> All Awards by PI`
   2. Enter PI name: "Smith, John"
   3. Review combined NIH and NSF awards
   4. Analyze funding patterns and research areas

3. **Institution Funding Landscape** — Understand funding landscape for your institution.

   Workflow:
   1. Run `Moade: S -> All Grants by Institution`
   2. Enter: "University of Wisconsin"
   3. Review past awards and current opportunities
   4. Merge strategy: "grouped" to separate opportunities from awards

4. **Comparative Analysis** — Compare NIH and NSF funding for a research area.

   Workflow:
   1. Run unified search with keyword
   2. Review `bySource` breakdown
   3. Compare funding amounts, timelines, and focus areas
   4. Use interleaved merge strategy for side-by-side comparison

**Complementary Workflow**:
```
1. Unified Search → Find all relevant grants/opportunities
2. Filter by source → Separate opportunities from awards
3. Individual APIs → Deep dive into specific grants
4. Grants.gov → Check eligibility and deadlines
5. NIH/NSF APIs → Analyze funded projects for proposal insights
```

#### Best Practices

- Use unified search for initial broad discovery
- Use chronological merge for finding recent activity
- Use amount merge for finding large grants
- Use grouped merge to separate opportunities from awards
- Enable deduplication to avoid seeing duplicates
- Check `bySource` errors to diagnose API issues
- Fall back to individual APIs for advanced features

#### Comparison to Individual APIs

- **Unified**: Broad discovery, comprehensive coverage, single interface
- **NIH API**: NIH-specific features (publications, clinical trials, RePORTER)
- **NSF API**: NSF-specific features (project outcomes, program details)
- **Grants.gov**: Detailed eligibility, application procedures, deadlines

The unified grants search **complements** the individual API integrations — all four integrations work independently and can be used together in workflows.

**Resources**:
- [NIH API](#4-nih-api-nihpy)
- [NSF API](#8-nsf-api-nsf_apipy)
- [Grants.gov API](#7-grantsgoV-api-grants_govpy)

---

### 10. Box API (`box.py`)
**Purpose**: Box content management, sharing, search, events, and webhooks

**Location**: `scripts/box.py`

**Client**: `src/box-client.js`

**Key Features**:
- List folders/files, create folders
- Small and chunked uploads, downloads
- Create shared links with permissions
- Search files/folders with filters
- Register webhooks and consume enterprise events

**Configuration**:
```json
{
  "moade.box.scriptPath": "/path/to/custom/box.py"
}
```

**Example Usage**:
```javascript
const box = require("./src/box-client");

// List root items
const items = await box.listFolder("0", 50);

// Create a folder
const created = await box.createFolder("My Folder", "0");

// Search
const hits = await box.search("quarterly report", 20);
```

---

### 11. ProPublica Forensics API (`publica_forensics.py`)
**Purpose**: Coroner/medical examiner system discovery and county/system detail lookups

**Location**: `scripts/publica_forensics.py`

**Client**: `src/publica-client.js`

**Key Features**:
- Raw endpoint wrappers:
  - `listGeos()`
  - `getGeo(geoId)`
  - `listSystems()`
  - `getSystem(systemId)`
- Normalization helpers:
  - `parseGeo(rawGeo)`
  - `parseSystem(rawSystem)`
  - `extractLatestStats(system, statKeys?)`
- VS Code command flows:
  - Search/list geos
  - Lookup geo by county FIPS
  - Lookup system by ID
  - View normalized details + open external links

**Configuration**:
```json
{
  "moade.publica.scriptPath": "/path/to/publica_forensics.py",
  "moade.publica.timeout": 30000,
  "moade.publica.apiKey": ""
}
```

**Observed endpoint reliability used by the client**:
- County FIPS route works (`geos/48029.json`)
- System ID route works (`systems/39.json`)
- State abbreviation route is not used as a dependency

---

### 12. DW RSS API (`dw_rss.py`)
**Purpose**: Browse Deutsche Welle RSS feeds (Atom/RDF/XML) and inspect recent entries

**Location**: `scripts/dw_rss.py`

**Client**: `src/dw-client.js`

**Key Features**:
- Feed catalog and format-aware URL resolution
- Raw feed fetch by URL
- Normalized feed parsing for Atom, RSS 2.0 XML, and RDF/RSS 1.0
- VS Code command flows:
  - List DW feeds
  - Load feed by custom URL
  - Quick access to DW Top Stories

**Configuration**:
```json
{
  "moade.dw.scriptPath": "/path/to/dw_rss.py",
  "moade.dw.timeout": 30000
}
```

**Source**:
- [DW RSS feed overview](https://corporate.dw.com/en/rss-feeds/a-68693346)

---

## Common Patterns

### Health Check

All clients provide an `isAvailable()` method:

```javascript
const isReady = await inciteful.isAvailable();
if (!isReady) {
  vscode.window.showErrorMessage("Inciteful API not available");
}
```

### Error Handling

All clients throw descriptive errors:

```javascript
try {
  const results = await openalex.search("query");
} catch (err) {
  if (err.message.includes("exited with code")) {
    // Python execution error
  } else if (err.message.includes("Failed to parse")) {
    // JSON parsing error
  } else if (err.message.includes("timed out")) {
    // Timeout error
  }
}
```

### Timeout Configuration

All `exec*Code()` functions accept a timeout option:

```javascript
const results = await inciteful.searchPapers("query", 10);
// Uses default 30s timeout

const resultsLong = await nih.searchProjects(criteria, null, 500);
// May need custom timeout for large queries
```

---

## Requirements

### Python Environment

The canonical Meta clients require Python 3.10+ with these core packages:
- `requests>=2.31.0`
- `urllib3>=2.0.0`

### Optional Packages

- **Zotero**: `rich`, `pypdf`, `openai` (for advanced features)
- **NIH**: No additional requirements
- **Inciteful**: No additional requirements
- **OpenAlex**: No additional requirements

### Installation

The extension installer creates its Python runtime and installs
`requirements.vscode.txt`. Inciteful itself has no optional dependency or API
key. Contributors can regenerate the bundled clients from
`_code/extension/` with `npm run sync:inciteful`. The command refreshes the
package and its runtime dependencies, then verifies hash parity.

---

## Development and Troubleshooting

For client health checks, debugging tips, the new-source onboarding checklist, and troubleshooting (Python not found, import errors, missing or stale synced copies, timeout errors, JSON parsing errors), see **CONTRIBUTING.md** → [Testing API clients](./CONTRIBUTING.md#testing-api-clients), [New Source Onboarding Checklist](./CONTRIBUTING.md#new-source-onboarding-checklist), and [API Troubleshooting](./CONTRIBUTING.md#api-troubleshooting).

---

## Future Enhancements

Potential improvements to the API integrations:

- [ ] Streaming output for long operations
- [ ] Progress bar integration for bulk operations
- [ ] Shared caching layer across APIs
- [ ] Batch operations support
- [ ] WebSocket communication for real-time updates
- [ ] Unified search across all APIs
- [ ] Result deduplication and merging

---

## VS Code Commands

### Example: Unified Literature Search

```javascript
// In extension.js or new command file
const inciteful = require("./src/inciteful-client");
const openalex = require("./src/openalex-client");
const vscode = require("vscode");

async function unifiedLiteratureSearch() {
  const query = await vscode.window.showInputBox({
    prompt: "Search academic literature",
    placeHolder: "Enter search query..."
  });

  if (!query) return;

  try {
    // Search both APIs in parallel
    const [incResults, oaResults] = await Promise.all([
      inciteful.searchPapers(query, 10),
      openalex.search(query, 10)
    ]);

    // Merge and deduplicate results
    const combined = [...incResults, ...oaResults.results];

    // Show results in Quick Pick
    const items = combined.map(paper => ({
      label: paper.title || paper.display_name || "Untitled",
      description: paper.year || paper.publication_year || "",
      detail: paper.id || "",
      paper: paper
    }));

    const selected = await vscode.window.showQuickPick(items);

    if (selected) {
      // Insert citation at cursor
      const editor = vscode.window.activeTextEditor;
      if (editor) {
        const citation = `\\cite{${selected.paper.id}}`;
        editor.edit(builder => {
          builder.insert(editor.selection.active, citation);
        });
      }
    }
  } catch (err) {
    vscode.window.showErrorMessage(`Search failed: ${err.message}`);
  }
}
```

---

## See Also

- **Zotero**: [ZOT_INTEGRATION.md](./ZOT_INTEGRATION.md)
- **Python APIs**: [`scripts/`](scripts/)
- **NIH Details**: [`scripts/nih/`](scripts/nih/)
- **Moade Manual**: [MANUAL.md](./MANUAL.md)
- **Client Implementations**:
  - [src/inciteful-client.js](./src/inciteful-client.js)
  - [src/openalex-client.js](./src/openalex-client.js)
  - [src/nih-client.js](./src/nih-client.js)
  - [src/arch-client.js](./src/arch-client.js)
  - [src/books-client.js](./src/books-client.js)
  - [src/grants-client.js](./src/grants-client.js)
  - [src/nsf-client.js](./src/nsf-client.js)
  - [src/zot-client.js](./src/zot-client.js)
