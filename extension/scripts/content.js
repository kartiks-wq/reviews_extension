/**
 * Rankyfy Content Script - Google Maps Full 300+ Reviews Infinite Scraper
 * Always switches to the Reviews tab FIRST (never scrolls Overview/Menu/Hours/About)
 * and keeps scrolling incrementally until ALL reviews are harvested.
 */

(function () {
  console.log('[Rankyfy] Full review scraper v2.6 initialized.');

  let isAutoScrolling = false;
  let autoScrollInterval = null;
  let collectedReviewsMap = new Map();
  let lastPlaceKey = null;

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function isVisible(el) {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 && window.getComputedStyle(el).visibility !== 'hidden';
  }

  function clickElementReliably(el) {
    if (!el) return;
    try {
      el.scrollIntoView({ block: 'center', inline: 'nearest' });
    } catch (e) {}
    try {
      el.focus({ preventScroll: true });
    } catch (e) {}

    const rect = el.getBoundingClientRect();
    const opts = {
      bubbles: true,
      cancelable: true,
      view: window,
      clientX: rect.left + rect.width / 2,
      clientY: rect.top + rect.height / 2,
      button: 0
    };

    try {
      el.dispatchEvent(new PointerEvent('pointerdown', opts));
      el.dispatchEvent(new MouseEvent('mousedown', opts));
      el.dispatchEvent(new PointerEvent('pointerup', opts));
      el.dispatchEvent(new MouseEvent('mouseup', opts));
    } catch (e) {}

    try {
      el.click();
    } catch (e) {}
  }

  function getPlaceKey() {
    const url = window.location.href;
    const match = url.match(/\/maps\/place\/([^/@]+)/);
    return match ? match[1] : url.slice(0, 60);
  }

  function checkPlaceChange() {
    const currentKey = getPlaceKey();
    if (lastPlaceKey && lastPlaceKey !== currentKey) {
      // Do not abort active auto-scroll when Google Maps transitions from /maps/search/ -> /maps/place/
      const isInitialSearchTransition = lastPlaceKey.includes('/maps/search') || currentKey.includes('/maps/search');
      if (isInitialSearchTransition) {
        lastPlaceKey = currentKey;
        return;
      }

      console.log('[Reviews Collector] Place changed to ' + currentKey + '. Resetting collection.');
      collectedReviewsMap.clear();
      if (isAutoScrolling) {
        clearInterval(autoScrollInterval);
        autoScrollInterval = null;
        isAutoScrolling = false;
      }
    }
    lastPlaceKey = currentKey;
  }

  function isReviewsTabNode(el) {
    if (!el) return false;
    const label = (el.getAttribute('aria-label') || '').trim().toLowerCase();
    const text = (el.textContent || '').trim().toLowerCase();
    if (label.includes('write') || text.includes('write')) return false;
    return (
      text === 'reviews' ||
      /^reviews(\s*\(|$)/i.test(text) ||
      label === 'reviews' ||
      /^reviews(\s+for\b|\s*\(|$)/i.test(label)
    );
  }

  /**
   * In Google Maps double-card (split-pane) views, the left card is Results and the right card
   * is the Place Detail panel (containing Overview/Reviews/About tabs, h1.DUwDvf, and review cards).
   * Always select the Place Detail panel rather than the first div[role="main"].
   */
  function getPlaceDetailRoot() {
    const mains = Array.from(document.querySelectorAll('div[role="main"]')).filter(isVisible);
    for (let i = mains.length - 1; i >= 0; i--) {
      if (mains[i].querySelector('[role="tablist"], button[role="tab"], h1.DUwDvf, div.jftiEf, button.HHrUdb')) {
        return mains[i];
      }
    }
    const tablist = Array.from(document.querySelectorAll('[role="tablist"]')).find(isVisible);
    if (tablist) {
      return tablist.closest('div[role="main"]') || tablist.parentElement || document;
    }
    return mains[mains.length - 1] || document;
  }

  /**
   * Determine with certainty if we are currently on the Google Maps Reviews tab.
   * NEVER returns true when Overview/Menu/About tab is active or "More reviews" button is visible.
   */
  function isReviewsTabActive() {
    const mainRoot = getPlaceDetailRoot();
    const tabs = Array.from(
      mainRoot.querySelectorAll('[role="tablist"] [role="tab"], button[role="tab"], div[role="tab"], a[role="tab"]')
    ).filter(isVisible);

    // If tabs exist in the header, trust aria-selected strictly
    const reviewTab = tabs.find(isReviewsTabNode);
    if (reviewTab) {
      return reviewTab.getAttribute('aria-selected') === 'true';
    }

    // If any non-Reviews tab is explicitly selected, we are NOT on Reviews
    const selectedOtherTab = tabs.find((t) => t.getAttribute('aria-selected') === 'true' && !isReviewsTabNode(t));
    if (selectedOtherTab) {
      return false;
    }

    // Overview shows a "More reviews (...)" button at the bottom of its 3 preview cards
    const allButtons = Array.from(mainRoot.querySelectorAll('button, a, [role="button"]')).filter(isVisible);
    const hasMoreReviewsBtn = allButtons.some((b) => {
      const t = (b.textContent || '').trim().toLowerCase();
      const l = (b.getAttribute('aria-label') || '').trim().toLowerCase();
      return t.startsWith('more reviews') || l.startsWith('more reviews');
    });
    if (hasMoreReviewsBtn) {
      return false;
    }

    // Only if no tab bar or Overview button is present, check for full-reviews controls
    const sortBtn = mainRoot.querySelector('button[aria-label="Sort reviews" i], button[data-value="Sort"]');
    if (sortBtn && isVisible(sortBtn)) {
      return true;
    }

    return false;
  }

  /**
   * Find the clickable element that opens the full Google Maps Reviews tab/view
   */
  function findReviewsTriggerElement() {
    const mainRoot = getPlaceDetailRoot();

    // 1. Exact "Reviews" tab in the place tablist
    const tabs = Array.from(
      mainRoot.querySelectorAll('[role="tablist"] [role="tab"], button[role="tab"], div[role="tab"], a[role="tab"], [role="tablist"] button')
    ).filter(isVisible);

    for (const tab of tabs) {
      if (isReviewsTabNode(tab)) {
        return tab;
      }
    }

    // 2. Fallback: clickable review count button near the business rating (e.g., "372 reviews")
    const countBtn = mainRoot.querySelector('button.HHrUdb[aria-label*="review" i]');
    if (countBtn && isVisible(countBtn)) {
      const label = (countBtn.getAttribute('aria-label') || '').toLowerCase();
      if (!label.includes('write')) return countBtn;
    }

    // 3. Fallback: "More reviews (...)" button or any "N reviews" button on Overview
    const candidates = Array.from(mainRoot.querySelectorAll('button, a, [role="button"]')).filter(isVisible);
    for (const el of candidates) {
      const t = (el.textContent || '').trim().toLowerCase();
      const l = (el.getAttribute('aria-label') || '').trim().toLowerCase();
      if (l.includes('write') || t.includes('write')) continue;
      if (t.startsWith('more reviews') || l.startsWith('more reviews')) {
        return el;
      }
    }

    for (const el of candidates) {
      const t = (el.textContent || '').trim().toLowerCase();
      const l = (el.getAttribute('aria-label') || '').trim().toLowerCase();
      if (l.includes('write') || t.includes('write')) continue;
      if (/^[\d,]+\s+reviews?$/i.test(t) || /^[\d,]+\s+reviews?$/i.test(l)) {
        return el;
      }
    }

    return null;
  }

  /**
   * Open the Reviews tab from Search results / Overview / Menu / About BEFORE scrolling
   */
  async function ensureReviewsTabOpen() {
    // 1. If Google Maps is showing search results list (no tablist or main heading yet), open the first result
    const hasTabs = document.querySelector('[role="tablist"], button[role="tab"]');
    if (!hasTabs) {
      const firstResult = document.querySelector('div.Nv2PK a.hfpxzc, a.hfpxzc[href*="/maps/place/"]');
      if (firstResult && isVisible(firstResult)) {
        console.log('[Rankyfy] Search results detected, opening first listing...');
        clickElementReliably(firstResult);
        for (let i = 0; i < 20; i++) {
          await sleep(200);
          if (document.querySelector('[role="tablist"], button[role="tab"], button.HHrUdb')) break;
        }
      }
    }

    if (isReviewsTabActive()) {
      return true;
    }

    // 2. Try finding & clicking the Reviews tab / trigger up to 3 attempts
    for (let attempt = 0; attempt < 3; attempt++) {
      let trigger = findReviewsTriggerElement();

      // If user already scrolled Overview down so header tabs scrolled away, scroll back to top
      if (!trigger) {
        const scroller = getScrollContainer();
        if (scroller && scroller.scrollTop > 0) {
          scroller.scrollTop = 0;
          await sleep(250);
          trigger = findReviewsTriggerElement();
        }
      }

      if (!trigger) {
        await sleep(300);
        trigger = findReviewsTriggerElement();
      }

      if (trigger) {
        console.log('[Rankyfy] Clicking Reviews trigger:', (trigger.getAttribute('aria-label') || trigger.textContent || '').trim());
        clickElementReliably(trigger);

        for (let i = 0; i < 12; i++) {
          await sleep(150);
          if (isReviewsTabActive()) {
            await sleep(500);
            return true;
          }
        }
      } else {
        await sleep(250);
      }
    }

    return isReviewsTabActive();
  }

  /**
   * Find the scrollable container for reviews on Google Maps
   */
  function getScrollContainer() {
    const mainRoot = getPlaceDetailRoot();

    // 1. Prefer the scrollable ancestor of a review card (must actually have overflow-y auto/scroll or dS8AEf)
    const card = mainRoot.querySelector('div.jftiEf, div[data-review-id]');
    if (card) {
      let cur = card.parentElement;
      while (cur && cur !== document.body) {
        const style = window.getComputedStyle(cur);
        if (
          cur.scrollHeight > cur.clientHeight + 5 &&
          (style.overflowY === 'auto' || style.overflowY === 'scroll' || cur.classList.contains('dS8AEf'))
        ) {
          return cur;
        }
        cur = cur.parentElement;
      }
    }

    // 2. Standard Google Maps review pane selectors scoped inside main region
    const standardPanes = [
      mainRoot.querySelector('div.m6QErb.DxyBCb.kA9KIf.dS8AEf'),
      mainRoot.querySelector('div[role="region"][aria-label*="Reviews"]'),
      mainRoot.querySelector('div.m6QErb.dS8AEf'),
      mainRoot.querySelector('div.m6QErb')
    ];

    for (const p of standardPanes) {
      if (p && p.scrollHeight > p.clientHeight) return p;
    }

    // 3. Fallback to scrollable container inside main panel
    const allScrollables = Array.from(mainRoot.querySelectorAll('div')).filter((d) => {
      const style = window.getComputedStyle(d);
      return d.scrollHeight > d.clientHeight && d.clientHeight > 250 && (style.overflowY === 'auto' || style.overflowY === 'scroll');
    });
    if (allScrollables.length > 0) {
      allScrollables.sort((a, b) => b.scrollHeight - a.scrollHeight);
      return allScrollables[0];
    }

    return null;
  }

  function harvestReviews() {
    checkPlaceChange();

    // Expand truncated review text STRICTLY inside review cards (never Menu/Hours/Overview "See more" buttons!)
    const moreBtns = document.querySelectorAll(
      'div.jftiEf button.w8nwRe, div[data-review-id] button.w8nwRe, div.jftiEf button[aria-label="See more"], div[data-review-id] button[aria-label="See more"]'
    );
    moreBtns.forEach((b) => {
      try {
        if (b.getAttribute('aria-expanded') !== 'true') {
          b.click();
        }
      } catch (e) {}
    });

    const reviewCards = document.querySelectorAll('div.jftiEf, div[data-review-id]');

    reviewCards.forEach((el, index) => {
      let authorName = null;
      const authorEl = el.querySelector('div.d4r55, button[data-href*="contrib"] div, div.X5PpBb, div.qfcTXd');
      if (authorEl && authorEl.textContent.trim()) {
        authorName = authorEl.textContent.trim();
      }

      if (!authorName) {
        const actionBtn = el.querySelector('button[aria-label*="Actions for"]');
        if (actionBtn) {
          const aria = actionBtn.getAttribute('aria-label') || '';
          const match = aria.match(/Actions for (.*?)'s review/i) || aria.match(/Actions for (.*)/i);
          if (match && match[1]) authorName = match[1].trim();
        }
      }

      if (!authorName) {
        authorName = `Reviewer #${index + 1}`;
      }

      let rating = 5;
      const starEl = el.querySelector('span.kvMYJc, span[role="img"][aria-label*="star"], span.z3HNkc, span[aria-label*="stars"]');
      if (starEl) {
        const ariaLabel = starEl.getAttribute('aria-label') || '';
        const match = ariaLabel.match(/(\d(?:\.\d)?)/);
        if (match) rating = Math.round(parseFloat(match[1]));
      }

      const textEl = el.querySelector('span.wiI7fc, div.MyEned, span[data-expandable-section]');
      const text = textEl ? textEl.textContent.trim() : '';

      const timeEl = el.querySelector('span.rsqaWe, span.dehysf, div.xRkPPb');
      const publishTime = timeEl ? timeEl.textContent.trim() : 'Recent';

      let replyText = null;
      const replyEl = el.querySelector('div.CDe7pd, div.wiI7fc[aria-label*="Response"]');
      if (replyEl) replyText = replyEl.textContent.trim();

      const reviewId = el.getAttribute('data-review-id') || `${authorName.replace(/\s+/g, '_')}_${rating}_${publishTime}`;

      const existing = collectedReviewsMap.get(reviewId);
      if (!existing || (text && text.length > (existing.text || '').length)) {
        collectedReviewsMap.set(reviewId, {
          review_id: reviewId,
          author_name: authorName,
          rating: rating,
          text: text,
          publish_time: publishTime,
          reply_text: replyText
        });
      }
    });

    return Array.from(collectedReviewsMap.values());
  }

  function extractBusinessInfo() {
    checkPlaceChange();
    const mainRoot = getPlaceDetailRoot();
    const url = window.location.href;
    let name = null;

    const titleEl = mainRoot.querySelector('h1.DUwDvf, h1');
    if (titleEl && titleEl.textContent.trim()) {
      name = titleEl.textContent.trim();
    }

    if (!name) {
      const placeMatch = url.match(/\/maps\/place\/([^/@]+)/);
      if (placeMatch && placeMatch[1]) {
        try {
          name = decodeURIComponent(placeMatch[1].replace(/\+/g, ' '));
        } catch (e) {}
      }
    }

    if (!name || name === 'Google Maps') {
      const searchInput = document.querySelector('input#searchboxinput');
      if (searchInput && searchInput.value) name = searchInput.value.trim();
    }

    let rating = 4.4;
    const ratingEl = mainRoot.querySelector('div.F7nice span[aria-hidden="true"], span.ceNzKf, span.fontDisplayLarge');
    if (ratingEl) rating = parseFloat(ratingEl.textContent.trim()) || 4.4;

    let total = 0;
    const totalEl = mainRoot.querySelector('div.F7nice span[aria-label*="reviews" i], div.F7nice span:last-child');
    if (totalEl) {
      const m = totalEl.textContent.match(/\(?([\d,]+)\)?/);
      if (m) total = parseInt(m[1].replace(/,/g, ''), 10);
    }

    return {
      name: name || 'Identified Business',
      place_id: getPlaceKey(),
      rating: rating,
      user_ratings_total: total,
      address: 'Google Maps Listing',
      maps_url: url
    };
  }

  /**
   * Continuous Auto-Scroll:
   * Strictly opens the Reviews tab FIRST before any scrolling or harvesting.
   */
  async function startAutoScroll(maxReviews = null) {
    if (isAutoScrolling) return;
    isAutoScrolling = true;
    if (autoScrollInterval) {
      clearInterval(autoScrollInterval);
      autoScrollInterval = null;
    }

    const tabReady = await ensureReviewsTabOpen();
    if (!isAutoScrolling) return;

    // Anchor place key AFTER Reviews tab navigation settles so SPA pushState doesn't abort scrolling
    lastPlaceKey = getPlaceKey();
    collectedReviewsMap.clear();
    if (tabReady) {
      harvestReviews();
    }

    // Check if initial batch already satisfies explicit maxReviews target
    if (maxReviews && collectedReviewsMap.size >= maxReviews) {
      stopAutoScroll();
      return;
    }

    let unchangedCount = 0;
    let lastLength = collectedReviewsMap.size;
    let lastScrollHeight = 0;

    autoScrollInterval = setInterval(() => {
      if (!isAutoScrolling) {
        clearInterval(autoScrollInterval);
        autoScrollInterval = null;
        return;
      }

      // CRITICAL GUARD: Never scroll Overview/Menu/About — ensure we are on the Reviews tab first!
      if (!isReviewsTabActive()) {
        const trigger = findReviewsTriggerElement();
        if (trigger) {
          clickElementReliably(trigger);
        } else {
          const scroller = getScrollContainer();
          if (scroller && scroller.scrollTop > 0) {
            scroller.scrollTop = 0;
          }
        }
        return;
      }

      const container = getScrollContainer();
      if (container) {
        if (container.scrollTop + container.clientHeight < container.scrollHeight - 700) {
          container.scrollTop += 650;
        } else {
          container.scrollTop = container.scrollHeight;
        }
        container.dispatchEvent(new Event('scroll', { bubbles: true }));

        if (container.scrollHeight === lastScrollHeight && unchangedCount >= 2) {
          // Scroll last review card into view and nudge to trigger lazy-loading spinner
          const cards = container.querySelectorAll('div.jftiEf, div[data-review-id]');
          const lastCard = cards.length ? cards[cards.length - 1] : null;
          if (lastCard) {
            try { lastCard.scrollIntoView({ behavior: 'auto', block: 'end' }); } catch (e) {}
          }
          if (unchangedCount % 4 === 0) {
            container.scrollTop = Math.max(0, container.scrollHeight - 250);
            setTimeout(() => {
              if (isAutoScrolling && container) {
                container.scrollTop = container.scrollHeight;
                container.dispatchEvent(new Event('scroll', { bubbles: true }));
              }
            }, 120);
          }
        }
        lastScrollHeight = container.scrollHeight;
      } else {
        window.scrollBy(0, 800);
      }

      const current = harvestReviews();

      try {
        chrome.runtime.sendMessage({
          action: 'AUTO_SCROLL_PROGRESS',
          count: current.length
        });
      } catch (e) {}

      if (maxReviews && current.length >= maxReviews) {
        stopAutoScroll();
        return;
      }

      if (current.length === lastLength) {
        unchangedCount++;
      } else {
        unchangedCount = 0;
        lastLength = current.length;
      }

      if ((current.length > 0 && unchangedCount >= 35) || (current.length === 0 && unchangedCount >= 25)) {
        stopAutoScroll();
      }
    }, 450);
  }

  function stopAutoScroll() {
    isAutoScrolling = false;
    if (autoScrollInterval) {
      clearInterval(autoScrollInterval);
      autoScrollInterval = null;
    }
    const finalReviews = harvestReviews();
    try {
      chrome.runtime.sendMessage({
        action: 'AUTO_SCROLL_FINISHED',
        count: finalReviews.length,
        reviews: finalReviews
      });
    } catch (e) {}
    return finalReviews;
  }

  // Register a single active message handler that always routes to the latest script instance
  window.__rankyfyOnMessage = (request, sender, sendResponse) => {
    if (request.action === 'CLEAR_REVIEWS') {
      collectedReviewsMap.clear();
      sendResponse({ status: 'cleared' });
      return true;
    }

    if (request.action === 'EXTRACT_BUSINESS') {
      sendResponse(extractBusinessInfo());
      return true;
    }

    if (request.action === 'WAIT_FOR_MAPS_READY') {
      const checkReady = () => Boolean(
        document.querySelector('[role="tablist"], button[role="tab"], div.Nv2PK a.hfpxzc, a.hfpxzc[href*="/maps/place/"], h1.DUwDvf')
      );
      if (checkReady()) {
        sendResponse({ ready: true });
        return true;
      }
      let checks = 0;
      const timer = setInterval(() => {
        checks++;
        if (checkReady() || checks >= 25) {
          clearInterval(timer);
          sendResponse({ ready: checkReady() });
        }
      }, 300);
      return true;
    }

    if (request.action === 'START_AUTO_SCROLL') {
      collectedReviewsMap.clear();
      const maxReviews = request.maxReviews ? parseInt(request.maxReviews, 10) : null;
      startAutoScroll(maxReviews)
        .then(() => {
          const cur = isReviewsTabActive() ? harvestReviews() : [];
          sendResponse({ status: 'started', count: cur.length, reviews: cur });
        })
        .catch((err) => {
          sendResponse({ status: 'error', message: err && err.message ? err.message : 'failed', count: 0, reviews: [] });
        });
      return true;
    }

    if (request.action === 'STOP_AUTO_SCROLL') {
      const res = stopAutoScroll();
      sendResponse({ status: 'stopped', count: res.length, reviews: res });
      return true;
    }

    if (request.action === 'GET_COLLECTED_REVIEWS') {
      const cur = isReviewsTabActive() ? harvestReviews() : Array.from(collectedReviewsMap.values());
      sendResponse({ reviews: cur, isScrolling: isAutoScrolling });
      return true;
    }

    if (request.action === 'SCRAPE_LIVE_REVIEWS') {
      collectedReviewsMap.clear();
      ensureReviewsTabOpen()
        .then(() => {
          const cur = harvestReviews();
          sendResponse({ status: 'success', reviews: cur });
        })
        .catch(() => {
          sendResponse({ status: 'error', reviews: [] });
        });
      return true;
    }
  };

  if (!window.__rankyfyListenerAttached) {
    window.__rankyfyListenerAttached = true;
    chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
      if (window.__rankyfyOnMessage) {
        return window.__rankyfyOnMessage(request, sender, sendResponse);
      }
    });
  }
})();
