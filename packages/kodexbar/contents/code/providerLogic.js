.pragma library

function providerId(value) {
    return String(value || "").trim().toLowerCase()
}

function normalizeProviderOrder(value) {
    var rawIds = String(value || "").split(",")
    var normalized = []
    var seen = {}
    for (var i = 0; i < rawIds.length; i++) {
        var id = providerId(rawIds[i])
        if (id.length === 0 || seen[id] === true) {
            continue
        }
        seen[id] = true
        normalized.push(id)
    }
    return normalized
}

function normalizeQuotaSelection(value) {
    return normalizeProviderOrder(value)
}

function acquisitionCandidates(source) {
    var normalizedSource = String(source || "detect").trim().toLowerCase() || "detect"
    return [{ provider: "", source: normalizedSource }]
}

function commandCandidates(configuredCommand) {
    var command = String(configuredCommand || "").trim()
    if (command.length === 0 || command === "codexbar" || command === "kodexbar-quotas") {
        return ["kodexbar-quotas", "codexbar"]
    }
    return [command]
}

function usageArguments(provider, source, includeStatus) {
    var args = ["usage", "--format", "json", "--json-only"]
    if (provider && provider !== "detect") {
        args.push("--provider", String(provider))
    }
    if (source && source !== "detect") {
        args.push("--source", String(source))
    }
    if (includeStatus === true) {
        args.push("--status")
    }
    return args
}

function costArguments() {
    return ["cost", "--format", "json", "--json-only"]
}

function shouldRefreshCost(now, lastFetchedAt, ttlSeconds, loading, visible) {
    if (loading === true || visible !== true) {
        return false
    }
    var timestamp = Number(lastFetchedAt)
    var ttlMilliseconds = Number(ttlSeconds) * 1000
    if (!isFinite(timestamp) || timestamp <= 0 || !isFinite(ttlMilliseconds) || ttlMilliseconds <= 0) {
        return true
    }
    return Number(now) - timestamp >= ttlMilliseconds
}

function normalizeCodexResetCredits(value) {
    // availableCount stays null when the provider reported nothing, so the UI can
    // tell "no such concept" apart from a real zero and render each accordingly.
    if (!value || typeof value !== "object") {
        return { availableCount: null, expiresAt: [] }
    }
    var credits = value
    var list = Array.isArray(credits.credits) ? credits.credits : []
    var expiresAt = []
    for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].expires_at) {
            expiresAt.push(String(list[i].expires_at))
        }
    }
    expiresAt.sort(function(left, right) {
        return new Date(left).getTime() - new Date(right).getTime()
    })
    return {
        availableCount: typeof credits.availableCount === "number" ? credits.availableCount : null,
        expiresAt: expiresAt
    }
}

function providerAccountKey(entry) {
    var provider = providerId(entry && entry.provider)
    // Prefer stable local profileId from kodexbar-quotas multi-account profiles.
    // Fall back to remote account email for upstream multi-entry providers.
    var profile = String(entry && entry.profileId || "").trim().toLowerCase()
    var account = String(entry && entry.account || "").trim().toLowerCase()
    return provider + "\u001f" + (profile || account)
}

function copyEntry(entry) {
    var copy = {}
    for (var property in entry) {
        copy[property] = entry[property]
    }
    return copy
}

function cacheLastGoodEntries(previous, entries) {
    var cached = Array.isArray(previous) ? previous.slice() : []
    var incoming = Array.isArray(entries) ? entries : []
    for (var i = 0; i < incoming.length; i++) {
        var entry = incoming[i]
        if (!entry || entry.errorMessage) {
            continue
        }
        var key = providerAccountKey(entry)
        var replaced = false
        for (var j = 0; j < cached.length; j++) {
            if (providerAccountKey(cached[j]) === key) {
                cached[j] = copyEntry(entry)
                replaced = true
                break
            }
        }
        if (!replaced) {
            cached.push(copyEntry(entry))
        }
    }
    return cached
}

function providerIds(entries) {
    var list = Array.isArray(entries) ? entries : []
    var ids = []
    var seen = {}
    for (var i = 0; i < list.length; i++) {
        var id = providerId(list[i] && list[i].provider)
        if (id.length === 0 || id === "all" || seen[id] === true) {
            continue
        }
        seen[id] = true
        ids.push(id)
    }
    return ids
}

function isRetryableProviderError(entry) {
    if (!entry || !entry.errorMessage) {
        return false
    }
    if (entry.errorRetryable === true) {
        return true
    }
    if (entry.errorRetryable === false) {
        return false
    }
    var category = providerId(entry.errorCategory)
    if (["rate_limit", "authentication", "authorization", "entitlement", "permanent"].indexOf(category) !== -1) {
        return false
    }
    if (["network", "timeout", "invalid_response"].indexOf(category) !== -1) {
        return true
    }
    var message = String(entry.errorMessage)
    if (/\b429\b|rate[ -]?limit|unauthenti|forbidden|credential|sign(?:ed)?\s*out|entitlement|subscription|not\s+included|no\s+(?:available\s+)?fetch\s+strategy/i.test(message)) {
        return false
    }
    return /network|timed?\s*out|timeout|invalid\s+(?:json|response)|unexpected\s+(?:json|response)|empty\s+output|no\s+output/i.test(message)
}

function startupRetryProviderIds(entries, cachedEntries, alreadyRetried) {
    var incoming = Array.isArray(entries) ? entries : []
    var cached = Array.isArray(cachedEntries) ? cachedEntries : []
    var attempted = alreadyRetried && typeof alreadyRetried === "object" ? alreadyRetried : {}
    // Healthy and cached are tracked per account/profile so a good codex.work
    // entry does not suppress the startup retry for a failed codex.personal.
    var healthyKeys = {}
    var cachedKeys = {}
    var retryable = []
    for (var cachedIndex = 0; cachedIndex < cached.length; cachedIndex++) {
        cachedKeys[providerAccountKey(cached[cachedIndex])] = true
    }
    for (var i = 0; i < incoming.length; i++) {
        if (!incoming[i] || incoming[i].errorMessage) {
            continue
        }
        healthyKeys[providerAccountKey(incoming[i])] = true
    }
    for (var j = 0; j < incoming.length; j++) {
        var entry = incoming[j]
        var provider = providerId(entry && entry.provider)
        var key = providerAccountKey(entry)
        if (provider.length === 0 || provider === "all" || healthyKeys[key]
                || cachedKeys[key] || attempted[provider]
                || retryable.indexOf(provider) !== -1) {
            continue
        }
        if (isRetryableProviderError(entry)) {
            retryable.push(provider)
        }
    }
    return retryable
}

function withoutProviders(entries, providers) {
    var list = Array.isArray(entries) ? entries : []
    var ids = Array.isArray(providers) ? providers : []
    var excluded = {}
    for (var i = 0; i < ids.length; i++) {
        var id = providerId(ids[i])
        if (id.length > 0) {
            excluded[id] = true
        }
    }
    var retained = []
    for (var j = 0; j < list.length; j++) {
        if (excluded[providerId(list[j] && list[j].provider)] !== true) {
            retained.push(list[j])
        }
    }
    return retained
}

function reconcileSeedCache(previous, seedEntries) {
    var seed = Array.isArray(seedEntries) ? seedEntries : []
    var cached = Array.isArray(previous) ? previous : []
    // Reconcile by provider+profile identity so removing a profile drops its cache.
    var allowedKeys = {}
    var hasSeedKeys = false
    for (var s = 0; s < seed.length; s++) {
        var seedKey = providerAccountKey(seed[s])
        if (seedKey.length > 1) {
            allowedKeys[seedKey] = true
            hasSeedKeys = true
        }
    }
    var allowedProviders = providerIds(seed)
    var allowedEntries = []
    for (var i = 0; i < cached.length; i++) {
        var cachedEntry = cached[i]
        var cachedKey = providerAccountKey(cachedEntry)
        if (hasSeedKeys) {
            if (allowedKeys[cachedKey] === true) {
                allowedEntries.push(cachedEntry)
            }
            continue
        }
        if (allowedProviders.indexOf(providerId(cachedEntry && cachedEntry.provider)) !== -1) {
            allowedEntries.push(cachedEntry)
        }
    }
    return cacheLastGoodEntries(allowedEntries, seed)
}

function isUnfetchableProviderError(entry) {
    if (!entry || !entry.errorMessage) {
        return false
    }
    return /\bno\s+(?:available\s+)?fetch\s+strategy\b|\bunfetchable\s+provider\b|\bprovider\s+cannot\s+be\s+fetched\b/i.test(String(entry.errorMessage))
}

function excludeUnfetchableProviderEntries(entries) {
    var list = Array.isArray(entries) ? entries : []
    var retained = []
    var droppedProviderIds = []
    for (var i = 0; i < list.length; i++) {
        var entry = list[i]
        if (!isUnfetchableProviderError(entry)) {
            retained.push(entry)
            continue
        }
        var id = providerId(entry && entry.provider)
        if (id.length > 0 && droppedProviderIds.indexOf(id) === -1) {
            droppedProviderIds.push(id)
        }
    }
    return { entries: retained, droppedProviderIds: droppedProviderIds }
}

function errorHidesCachedState(entry) {
    if (!entry || !entry.errorMessage) {
        return false
    }
    // Transient categories always keep the last good state visible: the quota
    // did not change, only the fetch failed.
    var category = providerId(entry.errorCategory)
    if (["network", "timeout", "invalid_response", "rate_limit"].indexOf(category) !== -1) {
        return false
    }
    if (entry.errorRetryable === true) {
        return false
    }
    if (entry.errorRetryable === false) {
        return true
    }
    if (["authentication", "authorization", "entitlement", "permanent"].indexOf(category) !== -1) {
        return true
    }
    // Legacy entries without structured metadata fall back to message text.
    var message = String(entry.errorMessage)
    return /unauthenti|forbidden|credential|sign(?:ed)?\s*out|entitlement|subscription|not\s+included|expired/i.test(message)
}

function cachedEntryForError(entry, cachedEntries) {
    if (errorHidesCachedState(entry)) {
        return []
    }
    var cached = Array.isArray(cachedEntries) ? cachedEntries : []
    var key = providerAccountKey(entry)
    for (var i = 0; i < cached.length; i++) {
        if (providerAccountKey(cached[i]) === key) {
            return [cached[i]]
        }
    }

    if (String(entry && (entry.profileId || entry.account) || "").trim().length > 0) {
        // Profile-scoped or account-scoped errors never expand to every sibling account.
        return []
    }
    var provider = providerId(entry && entry.provider)
    var providerMatches = []
    for (var j = 0; j < cached.length; j++) {
        if (providerId(cached[j] && cached[j].provider) === provider) {
            providerMatches.push(cached[j])
        }
    }
    return providerMatches
}

function mergeEntriesWithCache(entries, cachedEntries) {
    var incoming = Array.isArray(entries) ? entries : []
    var merged = []
    for (var i = 0; i < incoming.length; i++) {
        var entry = incoming[i] || {}
        if (!entry.errorMessage) {
            var fresh = copyEntry(entry)
            fresh.isCached = false
            merged.push(fresh)
            continue
        }
        var cached = cachedEntryForError(entry, cachedEntries)
        if (cached.length > 0) {
            for (var cachedIndex = 0; cachedIndex < cached.length; cachedIndex++) {
                var retained = copyEntry(cached[cachedIndex])
                retained.isCached = true
                retained.cachedErrorMessage = entry.errorMessage
                merged.push(retained)
            }
        } else {
            var failed = copyEntry(entry)
            failed.isCached = false
            merged.push(failed)
        }
    }
    return merged
}

function replaceProviderEntries(currentEntries, incomingEntries, providers, replaceAll) {
    var incoming = Array.isArray(incomingEntries) ? incomingEntries : []
    if (replaceAll === true) {
        return incoming.slice()
    }

    var current = Array.isArray(currentEntries) ? currentEntries : []
    var requested = Array.isArray(providers) ? providers : []
    var targets = {}
    for (var i = 0; i < requested.length; i++) {
        var requestedProvider = providerId(requested[i])
        if (requestedProvider.length === 0 || requestedProvider === "all") {
            continue
        }
        targets[requestedProvider] = true
    }
    var inserted = {}
    var result = []
    for (var j = 0; j < current.length; j++) {
        var currentEntry = current[j]
        var currentProvider = providerId(currentEntry && currentEntry.provider)
        if (!targets[currentProvider]) {
            result.push(currentEntry)
            continue
        }
        if (!inserted[currentProvider]) {
            for (var incomingIndex = 0; incomingIndex < incoming.length; incomingIndex++) {
                if (providerId(incoming[incomingIndex] && incoming[incomingIndex].provider) === currentProvider) {
                    result.push(incoming[incomingIndex])
                }
            }
            inserted[currentProvider] = true
        }
    }
    for (var target in targets) {
        if (inserted[target]) {
            continue
        }
        for (var pendingIndex = 0; pendingIndex < incoming.length; pendingIndex++) {
            if (providerId(incoming[pendingIndex] && incoming[pendingIndex].provider) === target) {
                result.push(incoming[pendingIndex])
            }
        }
    }
    return result
}

// After a live fetch for one or more providers, drop cached account rows that are
// no longer present so removed multi-account profiles cannot reappear on the panel.
function retainLiveAccountCache(cachedEntries, liveEntries, providers, replaceAll) {
    var cached = Array.isArray(cachedEntries) ? cachedEntries : []
    var live = Array.isArray(liveEntries) ? liveEntries : []
    if (replaceAll === true) {
        // A full seed must not forget a good reading when this pass only has a
        // soft failure (rate limit, network). Hard failures still replace it.
        var preserved = []
        for (var preservedIndex = 0; preservedIndex < cached.length; preservedIndex++) {
            var previous = cached[preservedIndex]
            var previousKey = providerAccountKey(previous)
            for (var liveIndex = 0; liveIndex < live.length; liveIndex++) {
                var liveEntry = live[liveIndex]
                if (providerAccountKey(liveEntry) !== previousKey) {
                    continue
                }
                if (liveEntry && liveEntry.errorMessage && !errorHidesCachedState(liveEntry)) {
                    preserved.push(previous)
                }
                break
            }
        }
        return cacheLastGoodEntries(preserved, live)
    }
    var targets = {}
    var list = Array.isArray(providers) ? providers : []
    for (var i = 0; i < list.length; i++) {
        var id = providerId(list[i])
        if (id.length > 0 && id !== "all") {
            targets[id] = true
        }
    }
    var liveKeys = {}
    var liveProvidersSeen = {}
    for (var j = 0; j < live.length; j++) {
        var liveProvider = providerId(live[j] && live[j].provider)
        liveProvidersSeen[liveProvider] = true
        liveKeys[providerAccountKey(live[j])] = true
    }
    var retained = []
    for (var k = 0; k < cached.length; k++) {
        var entry = cached[k]
        var provider = providerId(entry && entry.provider)
        if (!targets[provider]) {
            retained.push(entry)
            continue
        }
        // Provider was refreshed: keep only identities that the live response still has.
        if (liveKeys[providerAccountKey(entry)] === true) {
            retained.push(entry)
        }
    }
    // Ensure every healthy live row is in the cache even if it was never cached before.
    return cacheLastGoodEntries(retained, live)
}

function compactQuotaKey(value) {
    return String(value || "")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "")
}

function compactQuotaSelected(configuredSelection, provider, quotaKey, extra) {
    var selection = normalizeQuotaSelection(configuredSelection)
    var id = providerId(provider)
    var key = compactQuotaKey(quotaKey)
    if (selection.length === 0 || key.length === 0) {
        return false
    }

    var candidates = [key, id + "." + key]
    if (extra === true) {
        candidates.push("extras")
        candidates.push(id + ".extras")
    }
    for (var i = 0; i < selection.length; i++) {
        if (candidates.indexOf(selection[i]) !== -1) {
            return true
        }
    }
    return false
}

function antigravityQuotaGroup(quotaKey) {
    var key = compactQuotaKey(quotaKey)
    if (key.indexOf("gemini") === 0) {
        return "gemini"
    }
    if (key.indexOf("claude-gpt") === 0) {
        return "claude-gpt"
    }
    return ""
}

// Compact order matches other providers: five-hour (S / C5h) before weekly (W / CW).
function antigravityCompactRowRank(quotaKey) {
    var key = compactQuotaKey(quotaKey)
    if (key.indexOf("5h") !== -1) {
        return 0
    }
    if (key.indexOf("weekly") !== -1) {
        return 1
    }
    return 2
}

function antigravityQuotaSelected(configuredSelection, quotaKey) {
    var selection = normalizeQuotaSelection(configuredSelection)
    var key = compactQuotaKey(quotaKey)
    for (var i = 0; i < selection.length; i++) {
        if (selection[i].indexOf("antigravity.") === 0) {
            // Provider-scoped selection is explicit: only named windows appear.
            return compactQuotaSelected(configuredSelection, "antigravity", key, true)
        }
    }
    // Explicit extras or bare key selection (e.g. claude-gpt-5h) still works for all four.
    if (compactQuotaSelected(configuredSelection, "antigravity", key, true)) {
        return true
    }
    // Default primary/weekly (and equivalent generic selection) only surfaces the
    // Gemini model group in compact UI. Claude/GPT and unclassified windows stay
    // out of the tray text unless the user names them.
    if (antigravityQuotaGroup(key) !== "gemini") {
        return false
    }
    return compactQuotaSelected(configuredSelection, "antigravity", "primary", false)
        || compactQuotaSelected(configuredSelection, "antigravity", "weekly", false)
}

function grokWeeklyIsCanonicalCompact(entry) {
    // Grok has no Session/primary rate window. The weekly secondary pool is its
    // only quota surface and the canonical compact representation (badge W).
    if (providerId(entry && entry.provider) !== "grok") {
        return false
    }
    if (standardWindowVisible(entry && entry.compactPrimaryPercentLeft, entry && entry.primaryResetsAt)) {
        return false
    }
    return standardWindowVisible(entry && entry.secondaryPercentLeft, entry && entry.secondaryResetsAt)
}

function compactStandardWindowSelected(configuredSelection, entry, quotaKey, extra) {
    var id = providerId(entry && entry.provider)
    var key = compactQuotaKey(quotaKey)
    if (compactQuotaSelected(configuredSelection, id, key, extra)) {
        return true
    }
    // Product edge: primary-only selection still shows Grok weekly as W (never S),
    // because weekly is Grok's sole rate window. Default primary,weekly stays
    // single via the normal weekly match (no duplicate).
    if (id === "grok" && key === "weekly" && extra !== true
            && grokWeeklyIsCanonicalCompact(entry)
            && compactQuotaSelected(configuredSelection, id, "primary", false)) {
        return true
    }
    return false
}

function periodBadge(window) {
    if (!window || !window.periodType) {
        return ""
    }
    var period = String(window.periodType).toLowerCase()
    return period === "weekly" ? "W" : period === "monthly" ? "M" : "?"
}

function subscriptionWindowTitle(provider, usage) {
    if (usage && usage.isUnified === true) {
        return "The X Subscription"
    }
    if (providerId(provider) === "cursor") {
        return usage && usage.isUnified === false ? "Cursor Models" : "Included usage"
    }
    var type = usage && usage.secondary && usage.secondary.periodType
    return type === "weekly" ? "Weekly" : type === "monthly" ? "Monthly" : "Included usage"
}

function compactQuotaLabel(quotaKey, title, provider, window) {
    var explicit = periodBadge(window)
    if (explicit) {
        return explicit
    }
    if (providerId(provider) === "cursor" && compactQuotaKey(quotaKey) === "weekly") {
        return "?"
    }
    if (providerId(provider) === "hermes" && compactQuotaKey(quotaKey) === "weekly") {
        return "M"
    }
    if (providerId(provider) === "devin" && compactQuotaKey(quotaKey) === "primary") {
        return "D"
    }
    // A monthly/billing title overrides the generic weekly badge: Cursor's
    // billing cycle lives in the secondary slot but is not a weekly window.
    if (/\bmonth|monthly|billing\b/i.test(String(title || ""))) {
        return "M"
    }
    var labels = {
        // Keep the internal quota key as `primary`, but label it as Session in
        // compact UI because that is what CodexBar and the provider surfaces
        // call this window.
        "primary": "S",
        "weekly": "W",
        "tertiary": "T"
    }
    if (labels[quotaKey]) {
        return labels[quotaKey]
    }
    return title === "Fable only" ? "Fb" : compactTitleToken(title)
}

function compactQuotaPart(configuredSelection, provider, quotaKey, title, percentLeft, resetsAt, extra) {
    var key = compactQuotaKey(quotaKey)
    if (!compactQuotaSelected(configuredSelection, provider, key, extra)) {
        return ""
    }
    return compactValuePart(compactQuotaLabel(key, title, provider), percentLeft, resetsAt)
}

function compactExtraPart(configuredSelection, provider, title, percentLeft, resetsAt) {
    var key = compactQuotaKey(title)
    return compactQuotaPart(configuredSelection, provider, key, title, percentLeft, resetsAt, true)
}

function compactStandardQuotaPart(configuredSelection, entry, quotaKey, title, percentLeft, resetsAt, extra, window) {
    var key = compactQuotaKey(quotaKey)
    if (!compactStandardWindowSelected(configuredSelection, entry, key, extra)) {
        return ""
    }
    var provider = providerId(entry && entry.provider)
    var metadata = window || (entry && entry.windowMetadata && entry.windowMetadata[key])
    return compactValuePart(compactQuotaLabel(key, title, provider, metadata), percentLeft, resetsAt)
}

var quotaProducts = {
    1: { title: "API", color: "#22c7e8" },
    2: { title: "Grok Build", color: "#7c5cff" },
    3: { title: "Grok Plugins", color: "#b99aff" },
    4: { title: "Grok Chat", color: "#4f96ff" },
    5: { title: "Imagine", color: "#ff5ebe" },
    6: { title: "Voice", color: "#50b8ab" },
    7: { title: "Grok App Builder", color: "#d6a862" },
    8: { title: "Grok Tasks", color: "#c7cf59" },
    9: { title: "Grok Bot", color: "#f0b429" },
    10: { title: "Cursor", color: "#45d483" },
    11: { title: "Bugbot", color: "#ef7b62" }
}

function normalizeUsageSegments(segments, usedPercent) {
    var list = Array.isArray(segments) ? segments : []
    var strict = arguments.length > 1
    if (strict && (typeof usedPercent !== "number" || !isFinite(usedPercent)
            || usedPercent < 0 || usedPercent > 100)) {
        return []
    }
    var seen = {}
    var normalized = []
    for (var i = 0; i < list.length; i++) {
        var item = list[i]
        if (strict && (!item || typeof item.points !== "number" || !isFinite(item.points)
                || item.points < 0 || item.points > 100)) {
            return []
        }
        if (!item || typeof item !== "object") {
            continue
        }
        if (strict && item.productId !== undefined) {
            var id = item.productId
            if (typeof id !== "number" || !isFinite(id) || id <= 0 || Math.floor(id) !== id || seen[id]) {
                return []
            }
            seen[id] = true
        }
        var points = Number(item.points)
        if (!isFinite(points) || points <= 0) {
            continue
        }
        var productId = typeof item.productId === "number" ? item.productId : null
        var product = productId !== null ? quotaProducts[productId] : null
        var title = product ? product.title : String(item.title || "").trim()
        if (!title) {
            title = "Other surface"
        }
        var segment = { title: title, points: Math.max(0, Math.min(100, points)) }
        if (productId !== null) {
            segment.productId = productId
        }
        normalized.push(segment)
    }
    if (strict) {
        var sum = 0
        for (var j = 0; j < normalized.length; j++) {
            sum += normalized[j].points
        }
        if (sum > 100 || Math.abs(sum - usedPercent) > 0.001) {
            return []
        }
    }
    return normalized
}

function segmentLegendLabel(title, productId) {
    var product = quotaProducts[productId]
    return String(product ? product.title : (title || ""))
        .replace(/^Grok\s+/i, "")
        .trim() || "Other"
}

function formatSegmentPointsDisplay(points) {
    var value = Number(points)
    if (!isFinite(value)) {
        return "0"
    }
    return Math.abs(value - Math.round(value)) < 0.05
        ? String(Math.round(value))
        : String(Math.round(value * 10) / 10)
}

// Legend items for the segmented weekly bar. Each item keeps title for color
// lookup (same segmentBarColor as the track) and a short accessible text label.
// Header already shows used/left percent: do not append an "(of N%)" total here.
function formatSegmentLegendParts(segments) {
    var list = normalizeUsageSegments(segments)
    var parts = []
    for (var i = 0; i < list.length; i++) {
        var label = segmentLegendLabel(list[i].title, list[i].productId)
        var display = formatSegmentPointsDisplay(list[i].points)
        var part = { title: list[i].title, points: list[i].points, text: label + " " + display }
        if (list[i].productId !== undefined) {
            part.productId = list[i].productId
        }
        parts.push(part)
    }
    return parts
}

function segmentBarColor(title, index, productId) {
    if (quotaProducts[productId]) {
        return quotaProducts[productId].color
    }
    var key = String(title || "").toLowerCase()
    for (var id in quotaProducts) {
        if (quotaProducts[id].title.toLowerCase() === key) {
            return quotaProducts[id].color
        }
    }
    var palette = ["#7c5cff", "#22c7e8", "#ff5ebe", "#45d483", "#f0b429"]
    var stableIndex = productId !== undefined ? productId : index
    return palette[Math.abs(Number(stableIndex) || 0) % palette.length]
}

function standardWindowVisible(percentLeft, resetsAt) {
    if (percentLeft !== null && percentLeft !== undefined && !isNaN(percentLeft)) {
        return true
    }
    return Boolean(resetsAt)
}

// Only real window timing can locate a marker. Labels such as "Session" or
// "Weekly" are presentation hints and must not invent a duration.
function elapsedFraction(window, now) {
    if (!window || typeof now !== "number" || !isFinite(now)) {
        return -1
    }
    var end = Date.parse(window.resetsAt)
    if (!isFinite(end)) {
        return -1
    }
    var start
    if (window.startsAt) {
        start = Date.parse(window.startsAt)
    } else {
        var minutes = window.windowMinutes
        if (typeof minutes !== "number" || !isFinite(minutes) || minutes <= 0) {
            return -1
        }
        start = end - minutes * 60000
    }
    if (!isFinite(start) || start >= end || now < start || now > end) {
        return -1
    }
    return (now - start) / (end - start)
}

// Usage past the elapsed-time marker runs out before the reset at the current
// pace, however low the number still is. Unknown timing is never ahead.
function aheadOfPace(usedPercent, window, now) {
    if (usedPercent === null || usedPercent === undefined || isNaN(usedPercent)) {
        return false
    }
    var fraction = elapsedFraction(window, now)
    return fraction >= 0 && Number(usedPercent) > fraction * 100
}

// The 50/80 percent thresholds decide first; a window that would otherwise
// be good turns to warning when it is ahead of pace.
function pacedUsageStatus(usedPercent, window, now) {
    var status = compactUsageStatus(usedPercent)
    if (status === "good" && aheadOfPace(usedPercent, window, now)) {
        return "warning"
    }
    return status
}

function usageStatusRank(status) {
    var ranks = { "neutral": 0, "good": 1, "warning": 2, "error": 3 }
    return ranks[status] || 0
}

function standardWindowRow(quotaKey, title, percentLeft, resetsAt, detail, window) {
    if (!standardWindowVisible(percentLeft, resetsAt)) {
        return null
    }
    var usageKnown = percentLeft !== null && percentLeft !== undefined && !isNaN(percentLeft)
    return {
        title: title,
        percentLeft: usageKnown ? Number(percentLeft) : null,
        resetsAt: resetsAt || null,
        startsAt: window ? window.startsAt : undefined,
        windowMinutes: window ? window.windowMinutes : undefined,
        detail: detail || "",
        usageKnown: usageKnown,
        compactKey: compactQuotaKey(quotaKey),
        compactExtra: false,
        windowBadge: quotaWindowBadge(quotaKey, title, window)
    }
}

function quotaWindowBadge(quotaKey, title, window) {
    var explicit = periodBadge(window)
    if (explicit) {
        return explicit
    }
    var key = compactQuotaKey(quotaKey)
    var normalizedTitle = String(title || "")
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, " ")
        .replace(/^\s+|\s+$/g, "")
    if (/\bmonth|monthly|billing\b/.test(normalizedTitle)) {
        return "M"
    }
    var badges = {
        "primary": "S",
        "weekly": "W",
        "tertiary": "T"
    }
    if (badges[key]) {
        return badges[key]
    }
    if (/\bweekly\b/.test(normalizedTitle)) {
        return "W"
    }
    var duration = String(title || "").match(/\b(\d+)\s*[- ]?\s*(hour|day|week|h|d|w)\b/i)
    if (duration) {
        return duration[1] + duration[2].charAt(0).toLowerCase()
    }
    var token = compactTitleToken(title)
    return token.slice(0, Math.min(2, token.length)).toUpperCase()
}

function compactTitleToken(title) {
    return String(title || "Extra").replace(/[^A-Za-z0-9]+/g, "") || "Extra"
}

function uniqueExtraLabels(titles) {
    var list = Array.isArray(titles) ? titles : []
    var tokens = []
    var counts = {}
    for (var i = 0; i < list.length; i++) {
        var token = compactTitleToken(list[i])
        var key = token.toLowerCase()
        tokens.push({ token: token, key: key, fable: String(list[i]) === "Fable only" })
        counts[key] = (counts[key] || 0) + 1
    }

    var occurrences = {}
    var labels = []
    for (var j = 0; j < tokens.length; j++) {
        var current = tokens[j]
        var label = "Fb"
        if (!current.fable) {
            var length = Math.min(2, current.token.length)
            while (length < current.token.length) {
                var prefix = current.key.slice(0, length)
                var unique = true
                for (var otherIndex = 0; otherIndex < tokens.length; otherIndex++) {
                    var other = tokens[otherIndex]
                    if (other.key !== current.key && other.key.slice(0, length) === prefix) {
                        unique = false
                        break
                    }
                }
                if (unique) {
                    break
                }
                length++
            }
            label = current.token.slice(0, Math.max(1, length))
            label = label.charAt(0).toUpperCase() + label.slice(1).toLowerCase()
        }
        occurrences[current.key] = (occurrences[current.key] || 0) + 1
        if (counts[current.key] > 1) {
            label += " #" + occurrences[current.key]
        }
        labels.push(label)
    }
    return labels
}

function compactValuePart(label, percentLeft, resetsAt) {
    if (percentLeft !== null && percentLeft !== undefined && !isNaN(percentLeft)) {
        var used = Math.max(0, Math.min(100, 100 - Number(percentLeft)))
        var separator = label.indexOf(" #") !== -1 ? " " : ""
        return label + separator + Math.round(used) + "%"
    }
    return resetsAt ? label + " reset" : ""
}

function compactNumber(value) {
    if (value === null || value === undefined || isNaN(value)) {
        return ""
    }
    var rounded = Math.round(Number(value) * 100) / 100
    return String(rounded)
}

function compactUsedPercent(percentLeft) {
    if (percentLeft === null || percentLeft === undefined || isNaN(percentLeft)) {
        return null
    }
    return Math.max(0, Math.min(100, 100 - Number(percentLeft)))
}

function compactUsageStatus(usedPercent) {
    if (usedPercent === null || usedPercent === undefined || isNaN(usedPercent)) {
        return "neutral"
    }
    if (Number(usedPercent) >= 80) {
        return "error"
    }
    if (Number(usedPercent) >= 50) {
        return "warning"
    }
    return "good"
}

function entryHasReportedUsage(entry) {
    if (!entry || typeof entry !== "object") {
        return false
    }
    var rows = Array.isArray(entry.rows) ? entry.rows : []
    for (var i = 0; i < rows.length; i++) {
        var row = rows[i]
        if (row && row.usageKnown !== false
                && row.percentLeft !== null && row.percentLeft !== undefined
                && !isNaN(row.percentLeft)) {
            return true
        }
    }
    var fallbackFields = [
        entry.compactPrimaryPercentLeft,
        entry.secondaryPercentLeft,
        entry.tertiaryPercentLeft
    ]
    for (var j = 0; j < fallbackFields.length; j++) {
        if (fallbackFields[j] !== null && fallbackFields[j] !== undefined
                && !isNaN(fallbackFields[j])) {
            return true
        }
    }
    return false
}

function selectedExtraRows(entries, configuredSelection) {
    var byProvider = {}
    var list = Array.isArray(entries) ? entries : []
    for (var i = 0; i < list.length; i++) {
        var entry = list[i]
        var id = providerId(entry && entry.provider)
        var rows = entry && Array.isArray(entry.rows) ? entry.rows : []
        if (!byProvider[id]) {
            byProvider[id] = []
        }
        for (var j = 0; j < rows.length; j++) {
            var row = rows[j]
            var key = row && (row.compactKey || compactQuotaKey(row.title))
            if (row && row.compactExtra === true
                    && standardWindowVisible(row.percentLeft, row.resetsAt)
                    && (row.antigravityQuota === true
                        ? antigravityQuotaSelected(configuredSelection, key)
                        : compactQuotaSelected(configuredSelection, id, key, true))) {
                byProvider[id].push(row)
            }
        }
    }
    return byProvider
}

function elideCompactText(value, maximumCharacters) {
    var text = String(value || "")
    var limit = Math.max(4, Number(maximumCharacters) || 28)
    if (text.length <= limit) {
        return text
    }
    return text.slice(0, limit - 1).replace(/\s+$/g, "") + "…"
}

// How many whole chips fit in `limit` pixels. A negative limit means the strip
// is unconstrained. When something does not fit, the overflow control is
// reserved up front so the last visible chip is never sliced in half.
// `chipHeadroom` pads each chip in the reported natural width only. Plasma can
// allot a panel applet a pixel less than it asked for under fractional scaling,
// so the request carries slack while fitting tests the real chip widths.
function fitCompactStrip(chipWidths, spacing, tailWidth, overflowWidth, limit, chipHeadroom) {
    var widths = Array.isArray(chipWidths) ? chipWidths : []
    var gap = Math.max(0, Number(spacing) || 0)
    var tail = Math.max(0, Number(tailWidth) || 0)
    var overflow = Math.max(0, Number(overflowWidth) || 0)
    var headroom = Math.max(0, Number(chipHeadroom) || 0)
    var count = widths.length
    var content = 0
    for (var i = 0; i < count; i++) {
        content += Math.max(0, Number(widths[i]) || 0)
        if (i > 0) content += gap
    }
    if (tail > 0) {
        content += (content > 0 ? gap : 0) + tail
    }
    var natural = content + headroom * count
    if (!(Number(limit) >= 0) || content <= limit) {
        return {
            naturalWidth: natural,
            fittedCount: count,
            tailFits: tail > 0,
            hiddenCount: 0
        }
    }

    function reserve(hasContent) {
        if (!(overflow > 0)) {
            return 0
        }
        return overflow + (hasContent ? gap : 0)
    }

    var used = 0
    var fit = 0
    for (var j = 0; j < count; j++) {
        var chip = Math.max(0, Number(widths[j]) || 0)
        var next = used + (fit > 0 ? gap : 0) + chip
        if (next + reserve(true) > limit) {
            break
        }
        used = next
        fit++
    }
    var tailFits = false
    if (tail > 0) {
        var tailNext = used + (fit > 0 ? gap : 0) + tail
        if (tailNext + reserve(true) <= limit) {
            tailFits = true
        }
    }
    return {
        naturalWidth: natural,
        fittedCount: fit,
        tailFits: tailFits,
        hiddenCount: count - fit
    }
}

// Next width to request from the panel. It grows as soon as the content needs
// more room, so a stale request never hides a chip. It only shrinks once the
// drop exceeds `shrinkTolerance`, which keeps small text changes from jittering.
function settleRequestedWidth(current, measured, shrinkTolerance) {
    var now = Math.max(0, Number(current) || 0)
    var next = Math.max(0, Number(measured) || 0)
    var tolerance = Math.max(0, Number(shrinkTolerance) || 0)
    if (next > now || now - next > tolerance) {
        return next
    }
    return now
}

function sharedQuotaKey(entry) {
    var proof = entry && entry.sharedQuota
    var provider = providerId(entry && entry.provider)
    if ((provider !== "cursor" && provider !== "grok") || entry.isUnified !== true
            || !proof || proof.verified !== true || proof.authority !== "xai-account-team"
            || !proof.accountId || !proof.teamId || proof.pool !== "included"
            || !/^x-subscription:[a-f0-9]{64}$/.test(String(proof.id || ""))) {
        return ""
    }
    var window = entry.windowMetadata && entry.windowMetadata.weekly
    var start = window && Date.parse(window.startsAt)
    var end = window && Date.parse(window.resetsAt)
    if (typeof entry.secondaryPercentLeft !== "number" || !isFinite(entry.secondaryPercentLeft)
            || !window || !isFinite(start) || !isFinite(end) || start >= end
            || (window.periodType !== "weekly" && window.periodType !== "monthly")) {
        return ""
    }
    // The pool identity survives a reset. Older observations must not duplicate it.
    return proof.id + ":" + proof.accountId + ":" + proof.teamId
}

function groupSharedQuotaEntries(entries) {
    var result = []
    var positions = {}
    var list = Array.isArray(entries) ? entries : []
    for (var i = 0; i < list.length; i++) {
        var entry = list[i]
        var key = sharedQuotaKey(entry)
        if (!key || entry.errorMessage || positions[key] === undefined) {
            if (key && !entry.errorMessage) {
                positions[key] = result.length
            }
            result.push(entry)
            continue
        }
        var previous = result[positions[key]]
        // Pick one measurement, never add two observations of the same budget.
        var previousTime = Date.parse(previous.updatedAt) || 0
        var entryTime = Date.parse(entry.updatedAt) || 0
        var previousWindow = previous.windowMetadata.weekly
        var entryWindow = entry.windowMetadata.weekly
        var previousStart = Date.parse(previousWindow.startsAt)
        var entryStart = Date.parse(entryWindow.startsAt)
        var samePeriod = previousStart === entryStart
            && Date.parse(previousWindow.resetsAt) === Date.parse(entryWindow.resetsAt)
            && previousWindow.periodType === entryWindow.periodType
        var useEntry = entryStart > previousStart || entryStart === previousStart
            && (previous.isCached === true && entry.isCached !== true
                || (previous.isCached === true) === (entry.isCached === true) && entryTime > previousTime)
        var chosen = useEntry ? entry : previous
        var other = useEntry ? previous : entry
        var combined = {}
        for (var property in chosen) {
            combined[property] = chosen[property]
        }
        combined.name = "The X Subscription"
        combined.sharedMembers = (previous.sharedMembers || [{
            provider: previous.provider, profileId: previous.profileId, profileLabel: previous.profileLabel
        }]).concat(entry.sharedMembers || [{
            provider: entry.provider, profileId: entry.profileId, profileLabel: entry.profileLabel
        }])
        // Prepaid money is a separate observation, available from Grok even
        // when Cursor has the latest included-quota reading. Never add balances.
        var balanceOwner = null
        var balanceTime = 0
        var balanceCached = false
        var candidates = [previous, entry]
        for (var b = 0; b < candidates.length; b++) {
            var candidate = candidates[b]
            var balance = candidate.prepaidBalance
            if (!balance || balance.unit !== "cent" || balance.currency !== "USD"
                    || typeof balance.amount !== "number" || !isFinite(balance.amount)) {
                continue
            }
            var observed = Date.parse(candidate.prepaidBalanceUpdatedAt || candidate.updatedAt) || 0
            var held = typeof candidate.prepaidBalanceIsCached === "boolean"
                ? candidate.prepaidBalanceIsCached : candidate.isCached === true
            if (!balanceOwner || balanceCached && !held
                    || balanceCached === held && observed > balanceTime) {
                balanceOwner = candidate
                balanceTime = observed
                balanceCached = held
            }
        }
        if (balanceOwner) {
            combined.prepaidBalance = balanceOwner.prepaidBalance
            combined.prepaidBalanceUpdatedAt = balanceOwner.prepaidBalanceUpdatedAt || balanceOwner.updatedAt
            combined.prepaidBalanceIsCached = balanceCached
            combined.creditsRemaining = balanceOwner.prepaidBalance.amount > 0
                ? balanceOwner.prepaidBalance.amount / 100 : null
        }
        combined.rows = (chosen.rows || []).map(function(row) {
            if (!samePeriod || row.compactKey !== "weekly" || row.segments && row.segments.length
                    || Math.abs(chosen.secondaryPercentLeft - other.secondaryPercentLeft) > 0.001) {
                return row
            }
            var donors = other.rows || []
            for (var j = 0; j < donors.length; j++) {
                if (donors[j].compactKey === "weekly" && donors[j].segments) {
                    var copy = {}
                    for (var field in row) {
                        copy[field] = row[field]
                    }
                    copy.segments = donors[j].segments
                    copy.segmentLegendItems = donors[j].segmentLegendItems
                    return copy
                }
            }
            return row
        })
        result[positions[key]] = combined
    }
    return result
}

function composeCompactBlocks(entries, options) {
    var settings = options || {}
    var quotaSelection = settings.showUsed === false ? "" : settings.quotaSelection
    var orderedEntries = groupSharedQuotaEntries(filterAndOrderEntries(entries, settings.providerOrder))
    var selected = groupSharedQuotaEntries(filterCompactEntries(entries, settings.providerOrder, quotaSelection))
    // A provider-scoped selection can choose Cursor while the complete group
    // chooses Grok. Count accounts using the representative actually displayed.
    for (var ordinalIndex = 0; ordinalIndex < orderedEntries.length; ordinalIndex++) {
        var ordinalKey = sharedQuotaKey(orderedEntries[ordinalIndex])
        if (!ordinalKey) {
            continue
        }
        for (var selectedIndex = 0; selectedIndex < selected.length; selectedIndex++) {
            if (sharedQuotaKey(selected[selectedIndex]) === ordinalKey) {
                orderedEntries[ordinalIndex] = selected[selectedIndex]
                break
            }
        }
    }
    if (selected.length === 0) {
        return {
            hasSelection: false,
            provider: "",
            text: settings.noSelectionText || "No selection",
            blocks: []
        }
    }

    var providerCounts = {}
    for (var countIndex = 0; countIndex < orderedEntries.length; countIndex++) {
        var countId = providerId(orderedEntries[countIndex] && orderedEntries[countIndex].provider)
        providerCounts[countId] = (providerCounts[countId] || 0) + 1
    }

    var extras = selectedExtraRows(selected, settings.quotaSelection)
    var extraLabels = {}
    var extraCursors = {}
    for (var extraProvider in extras) {
        var titles = []
        for (var titleIndex = 0; titleIndex < extras[extraProvider].length; titleIndex++) {
            titles.push(extras[extraProvider][titleIndex].title)
        }
        extraLabels[extraProvider] = uniqueExtraLabels(titles)
        extraCursors[extraProvider] = 0
    }

    var blocks = []
    var blockTexts = []
    for (var i = 0; i < selected.length; i++) {
        var entry = selected[i]
        var id = providerId(entry && entry.provider)
        var selectionKey = popupSelectionKeyForEntry(entries, entry)
        var providerOrdinal = 0
        for (var orderedIndex = 0; orderedIndex < orderedEntries.length; orderedIndex++) {
            if (providerId(orderedEntries[orderedIndex] && orderedEntries[orderedIndex].provider) === id) {
                providerOrdinal++
            }
            if (orderedEntries[orderedIndex] === entry
                    || sharedQuotaKey(entry) && sharedQuotaKey(orderedEntries[orderedIndex]) === sharedQuotaKey(entry)) {
                break
            }
        }
        var block = []
        var quotaParts = []
        var ordinal = providerCounts[id] > 1 ? "#" + providerOrdinal : ""
        if (settings.showProvider !== false) {
            var providerLabel = entry.sharedMembers ? "X" : compactProviderLabel(entry.provider, entry.name)
            block.push(ordinal ? providerLabel + " " + ordinal : providerLabel)
        } else if (ordinal) {
            block.push(ordinal)
        }
        if (entry.errorMessage) {
            block.push("ERR")
            var errorText = block.join(" ")
            blockTexts.push(errorText)
            blocks.push({
                provider: id,
                selectionKey: selectionKey,
                ordinal: ordinal,
                error: true,
                cached: false,
                status: "error",
                worstUsedPercent: null,
                quotaText: "ERR",
                fullText: errorText,
                displayText: "ERR",
                glanceText: "ERR"
            })
            continue
        }
        var worstUsedPercent = null
        var worstPart = ""
        var worstStatus = "neutral"
        var entryRows = entry && Array.isArray(entry.rows) ? entry.rows : []
        if (settings.showUsed !== false) {
            var standard = [
                { key: "primary", title: "Primary", percentLeft: entry.compactPrimaryPercentLeft,
                    resetsAt: entry.primaryResetsAt, extra: false },
                { key: "weekly", title: "Weekly", percentLeft: entry.secondaryPercentLeft,
                    resetsAt: entry.secondaryResetsAt, extra: false },
                { key: "tertiary", title: "Tertiary", percentLeft: entry.tertiaryPercentLeft,
                    resetsAt: entry.tertiaryResetsAt, extra: true }
            ]
            var countBased = id === "muse" && entry.messagesToday !== null
                && entry.messagesToday !== undefined && !isNaN(entry.messagesToday)
            for (var standardIndex = 0; standardIndex < standard.length; standardIndex++) {
                var standardWindow = standard[standardIndex]
                if (countBased && standardWindow.percentLeft === null) {
                    continue
                }
                var standardPart = compactStandardQuotaPart(
                    settings.quotaSelection, entry, standardWindow.key, standardWindow.title,
                    standardWindow.percentLeft, standardWindow.resetsAt, standardWindow.extra)
                if (standardPart) {
                    block.push(standardPart)
                    quotaParts.push(standardPart)
                    var standardUsed = compactUsedPercent(standardWindow.percentLeft)
                    var standardTiming = null
                    for (var timingIndex = 0; timingIndex < entryRows.length; timingIndex++) {
                        if (entryRows[timingIndex] && entryRows[timingIndex].compactExtra !== true
                                && entryRows[timingIndex].compactKey === standardWindow.key) {
                            standardTiming = entryRows[timingIndex]
                            break
                        }
                    }
                    var standardStatus = pacedUsageStatus(standardUsed, standardTiming, settings.now)
                    if (usageStatusRank(standardStatus) > usageStatusRank(worstStatus)) {
                        worstStatus = standardStatus
                    }
                    if (standardUsed !== null
                            && (worstUsedPercent === null || standardUsed > worstUsedPercent)) {
                        worstUsedPercent = standardUsed
                        worstPart = standardPart
                    }
                }
            }
            var rows = entry && Array.isArray(entry.rows) ? entry.rows.slice() : []
            if (id === "antigravity") {
                rows.sort(function(left, right) {
                    var leftKey = left && (left.compactKey || compactQuotaKey(left.title))
                    var rightKey = right && (right.compactKey || compactQuotaKey(right.title))
                    return antigravityCompactRowRank(leftKey) - antigravityCompactRowRank(rightKey)
                })
            }
            for (var rowIndex = 0; rowIndex < rows.length; rowIndex++) {
                var row = rows[rowIndex]
                var key = row && (row.compactKey || compactQuotaKey(row.title))
                if (!row || row.compactExtra !== true
                        || !standardWindowVisible(row.percentLeft, row.resetsAt)
                        || (row.antigravityQuota === true
                            ? !antigravityQuotaSelected(settings.quotaSelection, key)
                            : !compactQuotaSelected(settings.quotaSelection, id, key, true))) {
                    continue
                }
                var cursor = extraCursors[id] || 0
                var label = row.compactLabel || (extraLabels[id] && extraLabels[id][cursor]
                    ? extraLabels[id][cursor]
                    : compactQuotaLabel(key, row.title, id))
                extraCursors[id] = cursor + 1
                var extraPart = compactValuePart(label, row.percentLeft, row.resetsAt)
                if (extraPart) {
                    block.push(extraPart)
                    quotaParts.push(extraPart)
                    var extraUsed = compactUsedPercent(row.percentLeft)
                    var extraStatus = pacedUsageStatus(extraUsed, row, settings.now)
                    if (usageStatusRank(extraStatus) > usageStatusRank(worstStatus)) {
                        worstStatus = extraStatus
                    }
                    if (extraUsed !== null
                            && (worstUsedPercent === null || extraUsed > worstUsedPercent)) {
                        worstUsedPercent = extraUsed
                        worstPart = extraPart
                    }
                }
            }
        }
        if (settings.showUsed !== false && entry.messagesToday !== null
                && entry.messagesToday !== undefined && !isNaN(entry.messagesToday)) {
            var messagesPart = compactNumber(entry.messagesToday) + " msgs"
            block.push(messagesPart)
            quotaParts.push(messagesPart)
        }
        if (settings.showCredits !== false && entry.creditsRemaining !== null
                && entry.creditsRemaining !== undefined && !isNaN(entry.creditsRemaining)
                && entry.creditsRemaining > 0) {
            var creditPart = "Cr " + compactNumber(entry.creditsRemaining)
            block.push(creditPart)
            quotaParts.push(creditPart)
        }
        if (block.length > 0) {
            var blockText = block.join(" ")
            var quotaText = quotaParts.join(" ")
            var hasQuotaPercent = worstUsedPercent !== null && worstUsedPercent !== undefined
            blockTexts.push(blockText)
            blocks.push({
                provider: id,
                selectionKey: selectionKey,
                ordinal: ordinal,
                error: false,
                // A held reading still has a real percent. Gray is only for a chip
                // with no number.
                cached: entry.isCached === true && !hasQuotaPercent,
                status: entry.isCached === true && !hasQuotaPercent
                    ? "neutral"
                    : worstStatus,
                worstUsedPercent: worstUsedPercent,
                quotaText: quotaText,
                fullText: blockText,
                displayText: elideCompactText(quotaText || blockText, settings.maximumCharacters || 28),
                glanceText: worstPart || (quotaParts.length > 0 ? quotaParts[0] : "")
            })
        }
    }
    return {
        hasSelection: true,
        provider: providerId(selected[0] && selected[0].provider),
        text: blockTexts.length > 0 ? blockTexts.join(" | ") : (settings.noFieldsText || "No compact fields"),
        blocks: blocks
    }
}

function composeCompactText(entries, options) {
    return composeCompactBlocks(entries, options)
}

function popupProviderPriority(provider) {
    var priorities = {
        "codex": 0,
        "claude": 1,
        "grok": 2,
        "antigravity": 3,
        "cursor": 4,
        "hermes": 5,
        "devin": 6,
        "muse": 7
    }
    var id = providerId(provider)
    return priorities[id] === undefined ? 100 : priorities[id]
}

function orderPopupEntries(entries) {
    var list = Array.isArray(entries) ? entries : []
    var ordered = []
    var maxPriority = -1
    for (var scan = 0; scan < list.length; scan++) {
        var scanned = popupProviderPriority(list[scan] && list[scan].provider)
        if (scanned < 100 && scanned > maxPriority) {
            maxPriority = scanned
        }
    }
    for (var priority = 0; priority <= maxPriority; priority++) {
        for (var i = 0; i < list.length; i++) {
            if (popupProviderPriority(list[i] && list[i].provider) === priority) {
                ordered.push(list[i])
            }
        }
    }
    for (var j = 0; j < list.length; j++) {
        if (popupProviderPriority(list[j] && list[j].provider) >= 100) {
            ordered.push(list[j])
        }
    }
    return ordered
}

function entrySelectionKey(entry, provider, occurrence) {
    var shared = sharedQuotaKey(entry)
    if (shared) {
        return shared
    }
    var profile = String(entry && entry.profileId || "").trim()
    if (profile.length > 0) {
        return provider + ":" + profile
    }
    return provider + ":" + occurrence
}

function decoratePopupEntries(entries) {
    var ordered = orderPopupEntries(groupSharedQuotaEntries(entries))
    var counts = {}
    var occurrences = {}
    var decorated = []
    for (var i = 0; i < ordered.length; i++) {
        var countId = providerId(ordered[i] && ordered[i].provider)
        counts[countId] = (counts[countId] || 0) + 1
    }
    for (var j = 0; j < ordered.length; j++) {
        var entry = ordered[j] || {}
        var id = providerId(entry.provider)
        occurrences[id] = (occurrences[id] || 0) + 1
        var ordinal = counts[id] > 1 ? occurrences[id] : 0
        var copy = {}
        for (var property in entry) {
            copy[property] = entry[property]
        }
        copy.providerId = id
        copy.profileId = String(entry.profileId || "").trim()
        copy.profileLabel = String(entry.profileLabel || "").trim()
        copy.accountOrdinal = ordinal
        copy.accountCount = counts[id]
        copy.selectionKey = entrySelectionKey(entry, id, occurrences[id])
        var displayBase = String(entry.name || entry.provider || "Provider")
        var tabBase = id === "antigravity" ? "Antigravity" : displayBase
        var profileLabel = copy.profileLabel
        if (profileLabel.length > 0 && counts[id] > 1) {
            copy.tabLabel = tabBase + " · " + profileLabel
            copy.displayName = displayBase + " · " + profileLabel
        } else {
            var ordinalSuffix = ordinal > 0 ? " #" + ordinal : ""
            copy.tabLabel = tabBase + ordinalSuffix
            copy.displayName = displayBase + ordinalSuffix
        }
        decorated.push(copy)
    }
    return decorated
}

function popupSelectionKeyForEntry(entries, targetEntry) {
    var shared = sharedQuotaKey(targetEntry)
    if (shared) {
        return shared
    }
    var ordered = orderPopupEntries(entries)
    var occurrences = {}
    for (var i = 0; i < ordered.length; i++) {
        var entry = ordered[i] || {}
        var id = providerId(entry.provider)
        occurrences[id] = (occurrences[id] || 0) + 1
        if (ordered[i] === targetEntry) {
            return entrySelectionKey(entry, id, occurrences[id])
        }
    }
    return ""
}

function activeEntryData(entries, selectionKey) {
    var decorated = decoratePopupEntries(entries)
    var selectedIndex = 0
    for (var i = 0; i < decorated.length; i++) {
        if (decorated[i].selectionKey === selectionKey) {
            selectedIndex = i
            break
        }
    }
    if (decorated.length === 0) {
        return { hasEntry: false, selectionKey: "", index: -1, entry: null, entries: decorated }
    }
    return {
        hasEntry: true,
        selectionKey: decorated[selectedIndex].selectionKey,
        index: selectedIndex,
        entry: decorated[selectedIndex],
        entries: decorated
    }
}

function attachProviderCostSummaries(entries, summaries) {
    var list = Array.isArray(entries) ? entries : []
    var source = summaries || {}
    var seen = {}
    var result = []
    for (var i = 0; i < list.length; i++) {
        var entry = list[i]
        var copy = {}
        for (var prop in entry) {
            copy[prop] = entry[prop]
        }
        var id = providerId(entry && entry.provider)
        copy.costSummaryOwner = seen[id] !== true
        copy.costSummary = copy.costSummaryOwner ? (source[id] || null) : null
        seen[id] = true
        result.push(copy)
    }
    return result
}

function sameProviderOrder(left, right) {
    return normalizeProviderOrder(left).join(",") === normalizeProviderOrder(right).join(",")
}

function migrateLegacyProvider(legacyProvider, currentOrder, defaultOrder, migrationDone) {
    if (migrationDone === true) {
        return { order: currentOrder, writeOrder: false, writeDone: false }
    }
    var legacy = providerId(legacyProvider || "detect")
    var personalized = !sameProviderOrder(currentOrder, defaultOrder)
    var target = defaultOrder
    if (legacy === "all") {
        target = ""
    } else if (legacy && legacy !== "detect") {
        target = legacy
    }
    return {
        order: personalized ? currentOrder : target,
        writeOrder: !personalized && String(currentOrder) !== String(target),
        writeDone: true
    }
}

function entryHasSelectedQuota(entry, configuredSelection) {
    if (normalizeQuotaSelection(configuredSelection).length === 0 || (entry && entry.errorMessage)) {
        return true
    }
    var standard = [
        { key: "primary", percentLeft: entry && entry.compactPrimaryPercentLeft, resetsAt: entry && entry.primaryResetsAt, extra: false },
        { key: "weekly", percentLeft: entry && entry.secondaryPercentLeft, resetsAt: entry && entry.secondaryResetsAt, extra: false },
        { key: "tertiary", percentLeft: entry && entry.tertiaryPercentLeft, resetsAt: entry && entry.tertiaryResetsAt, extra: true }
    ]
    for (var i = 0; i < standard.length; i++) {
        if (standardWindowVisible(standard[i].percentLeft, standard[i].resetsAt)
                && compactStandardWindowSelected(configuredSelection, entry, standard[i].key, standard[i].extra)) {
            return true
        }
    }
    var rows = entry && Array.isArray(entry.rows) ? entry.rows : []
    for (var j = 0; j < rows.length; j++) {
        var row = rows[j]
        if (row && row.compactExtra === true
                && standardWindowVisible(row.percentLeft, row.resetsAt)
                && (row.antigravityQuota === true
                    ? antigravityQuotaSelected(configuredSelection, row.compactKey || compactQuotaKey(row.title))
                    : compactQuotaSelected(configuredSelection, entry && entry.provider,
                        row.compactKey || compactQuotaKey(row.title), true))) {
            return true
        }
    }
    return false
}

function filterCompactEntries(entries, configuredOrder, configuredSelection) {
    var ordered = filterAndOrderEntries(entries, configuredOrder)
    var filtered = []
    for (var i = 0; i < ordered.length; i++) {
        if (entryHasSelectedQuota(ordered[i], configuredSelection)) {
            filtered.push(ordered[i])
        }
    }
    return filtered
}

function compactSelectionState(entries, configuredOrder, configuredSelection) {
    var selected = filterCompactEntries(entries, configuredOrder, configuredSelection)
    if (selected.length === 0) {
        return { hasSelection: false, provider: "", text: "No selection" }
    }
    return {
        hasSelection: true,
        provider: providerId(selected[0] && selected[0].provider),
        text: ""
    }
}

function appendProviderMatches(target, list, provider) {
    for (var i = 0; i < list.length; i++) {
        if (providerId(list[i] && list[i].provider) === provider) {
            target.push(list[i])
        }
    }
}

function filterAndOrderEntries(entries, configuredOrder) {
    var list = Array.isArray(entries) ? entries : []
    var order = normalizeProviderOrder(configuredOrder)
    if (order.length === 0) {
        return list.slice()
    }

    var filtered = []
    for (var i = 0; i < order.length; i++) {
        appendProviderMatches(filtered, list, order[i])
    }
    return filtered
}

function normalizeUsageWindows(provider, primary, secondary) {
    return { primary: primary, secondary: secondary }
}

function compactProviderLabel(provider, name) {
    var id = providerId(provider || name)
    var labels = {
        "codex": "Cx",
        "claude": "Cl",
        "grok": "Gk",
        "antigravity": "Ag",
        "opencodego": "Og",
        "cursor": "Cr",
        "hermes": "Hm",
        "devin": "Dv",
        "muse": "Mu",
        "gemini": "Gm"
    }
    if (labels[id]) {
        return labels[id]
    }
    var fallback = String(name || provider || "AI").trim()
    if (fallback.length <= 2) {
        return fallback || "AI"
    }
    return fallback.slice(0, 2)
}
