"use strict";

/**
 * Unified Grants API Client
 *
 * Orchestrates parallel searches across NIH, NSF, and Grants.gov APIs,
 * translates queries, normalizes results, and provides unified result sets.
 */

const nihClient = require("./nih-client");
const nsfClient = require("./nsf-client");
const grantsClient = require("./grants-client");
const vscode = require("vscode");

/**
 * Field mapping between unified schema and API-specific fields
 */
const FIELD_MAPPING = {
  // Title fields
  title: {
    nih: "project_title",
    nsf: "title",
    grants: "opportunity_title"
  },
  // Principal Investigator
  pi_name: {
    nih: "contact_pi_name",
    nsf: "pdPIName",
    grants: null  // Grants.gov doesn't have PI in opportunity data
  },
  // Institution/Organization
  institution: {
    nih: "organization_name",
    nsf: "awardeeName",
    grants: "agency_name"
  },
  // Funding amount
  amount: {
    nih: "award_amount",
    nsf: "fundsObligatedAmt",
    grants: "award_ceiling"
  },
  // Start/Post date
  start_date: {
    nih: "project_start_date",
    nsf: "startDate",
    grants: "post_date"
  },
  // End/Close date
  end_date: {
    nih: "project_end_date",
    nsf: "expDate",
    grants: "close_date"
  },
  // Unique identifier
  id: {
    nih: "core_project_num",
    nsf: "id",
    grants: "opportunity_id"
  },
  // Abstract/Description
  abstract: {
    nih: "abstract_text",
    nsf: "abstractText",
    grants: "description"
  }
};

/**
 * Query translation: Convert unified query to API-specific formats
 */

async function translateToNIH(unifiedQuery) {
  const criteria = {};

  if (unifiedQuery.keyword) {
    criteria.project_title = unifiedQuery.keyword;
  }

  if (unifiedQuery.pi_name) {
    criteria.contact_pi_name = unifiedQuery.pi_name;
  }

  if (unifiedQuery.institution) {
    criteria.organization_name = unifiedQuery.institution;
  }

  if (unifiedQuery.start_date_from || unifiedQuery.start_date_to) {
    criteria.project_start_date = {};
    if (unifiedQuery.start_date_from) {
      criteria.project_start_date.from = unifiedQuery.start_date_from;
    }
    if (unifiedQuery.start_date_to) {
      criteria.project_start_date.to = unifiedQuery.start_date_to;
    }
  }

  if (unifiedQuery.amount_min || unifiedQuery.amount_max) {
    criteria.award_amount_range = {};
    if (unifiedQuery.amount_min) {
      criteria.award_amount_range.min = unifiedQuery.amount_min;
    }
    if (unifiedQuery.amount_max) {
      criteria.award_amount_range.max = unifiedQuery.amount_max;
    }
  }

  return criteria;
}

async function translateToNSF(unifiedQuery) {
  const params = {};

  if (unifiedQuery.keyword) {
    params.keyword = unifiedQuery.keyword;
  }

  if (unifiedQuery.pi_name) {
    params.pdPIName = unifiedQuery.pi_name;
  }

  if (unifiedQuery.institution) {
    params.awardeeName = unifiedQuery.institution;
  }

  if (unifiedQuery.start_date_from) {
    // Convert YYYY-MM-DD to MM/DD/YYYY for NSF
    const date = new Date(unifiedQuery.start_date_from);
    params.startDateStart = `${String(date.getMonth() + 1).padStart(2, '0')}/${String(date.getDate()).padStart(2, '0')}/${date.getFullYear()}`;
  }

  if (unifiedQuery.start_date_to) {
    const date = new Date(unifiedQuery.start_date_to);
    params.startDateEnd = `${String(date.getMonth() + 1).padStart(2, '0')}/${String(date.getDate()).padStart(2, '0')}/${date.getFullYear()}`;
  }

  if (unifiedQuery.amount_min) {
    params.fundsObligatedAmtFrom = unifiedQuery.amount_min;
  }

  if (unifiedQuery.amount_max) {
    params.fundsObligatedAmtTo = unifiedQuery.amount_max;
  }

  params.rpp = unifiedQuery.limit || 25;

  return params;
}

async function translateToGrantsGov(unifiedQuery) {
  const filters = {};

  // Grants.gov is prospective opportunities, skip if searching by PI
  // (PI is not available in opportunity data)
  if (unifiedQuery.pi_name) {
    return null;  // Signal to skip Grants.gov for this query
  }

  if (unifiedQuery.institution) {
    filters.agencyName = unifiedQuery.institution;
  }

  if (unifiedQuery.start_date_from) {
    filters.postedDateFrom = unifiedQuery.start_date_from;
  }

  if (unifiedQuery.start_date_to) {
    filters.postedDateTo = unifiedQuery.start_date_to;
  }

  if (unifiedQuery.amount_min) {
    filters.awardFloorFrom = unifiedQuery.amount_min;
  }

  if (unifiedQuery.amount_max) {
    filters.awardCeilingTo = unifiedQuery.amount_max;
  }

  return filters;
}

/**
 * Result normalization: Convert API-specific results to unified schema
 */

function normalizeNIHResult(nihAward) {
  return {
    id: nihAward.core_project_num || nihAward.application_id,
    source: "NIH",
    type: "award",  // Past award
    title: nihAward.project_title || "(no title)",
    pi_name: nihAward.contact_pi_name || null,
    institution: nihAward.organization_name || null,
    amount: nihAward.award_amount || 0,
    start_date: nihAward.project_start_date || null,
    end_date: nihAward.project_end_date || null,
    abstract: nihAward.abstract_text || null,
    agency: "NIH",
    _raw: nihAward
  };
}

function normalizeNSFResult(nsfAward) {
  return {
    id: nsfAward.id,
    source: "NSF",
    type: "award",  // Past award
    title: nsfAward.title || "(no title)",
    pi_name: nsfAward.pdPIName || null,
    institution: nsfAward.awardeeName || null,
    amount: nsfAward.fundsObligatedAmt || 0,
    start_date: nsfAward.startDate || null,
    end_date: nsfAward.expDate || null,
    abstract: nsfAward.abstractText || null,
    agency: "NSF",
    _raw: nsfAward
  };
}

function normalizeGrantsGovResult(opportunity) {
  const amount = Number(
    opportunity.award_ceiling ??
    opportunity.awardCeiling ??
    opportunity.awardCeilingAmount ??
    0
  );
  return {
    id: opportunity.opportunity_id || opportunity.opportunityID || opportunity.oppId || opportunity.id,
    source: "Grants.gov",
    type: "opportunity",  // Future opportunity
    title: opportunity.opportunity_title || opportunity.opportunityTitle || "(no title)",
    pi_name: null,  // Not available in opportunity data
    institution: opportunity.agency || opportunity.agency_name || opportunity.agencyName || null,
    amount: Number.isFinite(amount) ? amount : 0,
    start_date: opportunity.post_date || opportunity.postDate || null,
    end_date: opportunity.close_date || opportunity.closeDate || null,
    abstract: opportunity.description || opportunity.synopsis || null,
    agency: opportunity.agency_code || opportunity.agencyCode || opportunity.agency || "Unknown",
    _raw: opportunity
  };
}

/**
 * Merging strategies for combining results from multiple sources
 */

function mergeChronological(results) {
  // Sort by start_date descending (most recent first)
  return results.sort((a, b) => {
    const dateA = new Date(a.start_date || 0);
    const dateB = new Date(b.start_date || 0);
    return dateB - dateA;
  });
}

function mergeByAmount(results) {
  // Sort by amount descending (highest funding first)
  return results.sort((a, b) => b.amount - a.amount);
}

function mergeGroupedBySource(results) {
  // Group by source, maintain order within groups
  const grouped = {
    NIH: results.filter(r => r.source === "NIH"),
    NSF: results.filter(r => r.source === "NSF"),
    "Grants.gov": results.filter(r => r.source === "Grants.gov")
  };

  return [
    ...grouped["Grants.gov"],  // Opportunities first
    ...grouped.NIH,
    ...grouped.NSF
  ];
}

function mergeInterleaved(results) {
  // Interleave results from each source
  const bySource = {
    NIH: results.filter(r => r.source === "NIH"),
    NSF: results.filter(r => r.source === "NSF"),
    "Grants.gov": results.filter(r => r.source === "Grants.gov")
  };

  const interleaved = [];
  const maxLen = Math.max(
    bySource.NIH.length,
    bySource.NSF.length,
    bySource["Grants.gov"].length
  );

  for (let i = 0; i < maxLen; i++) {
    if (bySource["Grants.gov"][i]) interleaved.push(bySource["Grants.gov"][i]);
    if (bySource.NIH[i]) interleaved.push(bySource.NIH[i]);
    if (bySource.NSF[i]) interleaved.push(bySource.NSF[i]);
  }

  return interleaved;
}

/**
 * Deduplication: Identify and remove duplicate grants across sources
 */

function deduplicateResults(results, strategy = "keep-first") {
  const seen = new Map();
  const deduplicated = [];

  for (const result of results) {
    // Create signature based on normalized title and institution
    const titleNorm = (result.title || "").toLowerCase().replace(/[^\w\s]/g, "").trim();
    const instNorm = (result.institution || "").toLowerCase().replace(/[^\w\s]/g, "").trim();
    const signature = `${titleNorm}|${instNorm}`;

    if (!seen.has(signature)) {
      seen.set(signature, result);
      deduplicated.push(result);
    } else if (strategy === "merge") {
      // Merge duplicate entries by combining sources
      const existing = seen.get(signature);
      if (!existing.sources) {
        existing.sources = [existing.source];
      }
      existing.sources.push(result.source);
      existing.source = existing.sources.join(", ");
    }
    // strategy === "keep-first": do nothing, skip duplicate
  }

  return deduplicated;
}

/**
 * Main unified search function
 */

async function unifiedSearch(unifiedQuery, options = {}) {
  const config = vscode.workspace.getConfiguration("moade.unifiedGrants");

  const enableNIH = options.enableNIH ?? config.get("enableNIH", true);
  const enableNSF = options.enableNSF ?? config.get("enableNSF", true);
  const enableGrantsGov = options.enableGrantsGov ?? config.get("enableGrantsGov", true);
  const mergeStrategy = options.mergeStrategy || config.get("mergeStrategy", "chronological");
  const deduplication = options.deduplication ?? config.get("deduplication", true);
  const timeout = options.timeout || config.get("timeout", 30000);

  const results = {
    unified: [],
    bySource: {
      NIH: { results: [], error: null, count: 0 },
      NSF: { results: [], error: null, count: 0 },
      "Grants.gov": { results: [], error: null, count: 0 }
    },
    metadata: {
      query: unifiedQuery,
      timestamp: new Date().toISOString(),
      mergeStrategy: mergeStrategy,
      deduplication: deduplication
    }
  };

  // Translate queries
  const nihQuery = enableNIH ? await translateToNIH(unifiedQuery) : null;
  const nsfQuery = enableNSF ? await translateToNSF(unifiedQuery) : null;
  const grantsQuery = enableGrantsGov ? await translateToGrantsGov(unifiedQuery) : null;

  // Execute searches in parallel
  const searches = [];

  if (nihQuery) {
    searches.push(
      Promise.race([
        nihClient.searchProjects(nihQuery, null, unifiedQuery.limit || 25)
          .then(response => ({
            source: "NIH",
            data: response.results || [],
            success: true
          }))
          .catch(error => ({
            source: "NIH",
            data: [],
            success: false,
            error: error.message
          })),
        new Promise((_, reject) =>
          setTimeout(() => reject(new Error("NIH search timeout")), timeout)
        )
      ]).catch(error => ({
        source: "NIH",
        data: [],
        success: false,
        error: error.message
      }))
    );
  }

  if (nsfQuery) {
    searches.push(
      Promise.race([
        nsfClient.searchAwards(nsfQuery)
          .then(response => ({
            source: "NSF",
            data: response.response?.award || [],
            success: true
          }))
          .catch(error => ({
            source: "NSF",
            data: [],
            success: false,
            error: error.message
          })),
        new Promise((_, reject) =>
          setTimeout(() => reject(new Error("NSF search timeout")), timeout)
        )
      ]).catch(error => ({
        source: "NSF",
        data: [],
        success: false,
        error: error.message
      }))
    );
  }

  if (grantsQuery) {
    searches.push(
      Promise.race([
        grantsClient.searchOpportunities(unifiedQuery.keyword || null, grantsQuery, unifiedQuery.limit || 25)
          .then(response => ({
            source: "Grants.gov",
            data: response.data || response.oppHits || response.opportunities || [],
            success: true
          }))
          .catch(error => ({
            source: "Grants.gov",
            data: [],
            success: false,
            error: error.message
          })),
        new Promise((_, reject) =>
          setTimeout(() => reject(new Error("Grants.gov search timeout")), timeout)
        )
      ]).catch(error => ({
        source: "Grants.gov",
        data: [],
        success: false,
        error: error.message
      }))
    );
  }

  // Wait for all searches to complete
  const searchResults = await Promise.all(searches);

  // Process results
  for (const searchResult of searchResults) {
    const source = searchResult.source;

    if (!searchResult.success) {
      results.bySource[source].error = searchResult.error;
      continue;
    }

    // Normalize results
    let normalized = [];
    if (source === "NIH") {
      normalized = searchResult.data.map(normalizeNIHResult);
    } else if (source === "NSF") {
      normalized = searchResult.data.map(normalizeNSFResult);
    } else if (source === "Grants.gov") {
      normalized = searchResult.data.map(normalizeGrantsGovResult);
    }

    results.bySource[source].results = normalized;
    results.bySource[source].count = normalized.length;
    results.unified.push(...normalized);
  }

  // Apply deduplication
  if (deduplication && results.unified.length > 0) {
    results.unified = deduplicateResults(results.unified, "keep-first");
  }

  // Apply merge strategy
  if (results.unified.length > 0) {
    switch (mergeStrategy) {
      case "chronological":
        results.unified = mergeChronological(results.unified);
        break;
      case "amount":
        results.unified = mergeByAmount(results.unified);
        break;
      case "grouped":
        results.unified = mergeGroupedBySource(results.unified);
        break;
      case "interleaved":
        results.unified = mergeInterleaved(results.unified);
        break;
      default:
        results.unified = mergeChronological(results.unified);
    }
  }

  return results;
}

/**
 * Quick search by keyword across all sources
 */
async function quickSearch(keyword, limit = 25) {
  return unifiedSearch({
    keyword: keyword,
    limit: limit
  });
}

/**
 * Search by PI name across NIH and NSF (skip Grants.gov)
 */
async function searchByPI(piName, limit = 25) {
  return unifiedSearch({
    pi_name: piName,
    limit: limit
  }, {
    enableGrantsGov: false  // Skip Grants.gov for PI searches
  });
}

/**
 * Search by institution across all sources
 */
async function searchByInstitution(institution, limit = 25) {
  return unifiedSearch({
    institution: institution,
    limit: limit
  });
}

/**
 * Check if all required clients are available
 */
async function isAvailable() {
  const checks = await Promise.all([
    nihClient.isAvailable().catch(() => false),
    nsfClient.isAvailable().catch(() => false),
    grantsClient.isAvailable().catch(() => false)
  ]);

  return {
    NIH: checks[0],
    NSF: checks[1],
    "Grants.gov": checks[2],
    available: checks[0] || checks[1] || checks[2]
  };
}

module.exports = {
  unifiedSearch,
  quickSearch,
  searchByPI,
  searchByInstitution,
  isAvailable,
  FIELD_MAPPING
};
