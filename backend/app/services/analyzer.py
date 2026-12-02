"""
Rankyfy Sentiment and Review Analysis Engine
Performs multi-dimensional analysis on Google Reviews:
- Sentiment classification (Positive, Neutral, Negative)
- Aspect-based extraction (Customer Service, Wait Time, Pricing, Quality, Cleanliness, Atmosphere)
- Critical keywords & pain-points detection
- Actionable AI-driven recommendations & automated response suggestions
"""
import re
from datetime import datetime

class ReviewAnalyzer:
    ASPECT_KEYWORDS = {
        "customer_service": ["service", "staff", "manager", "waiter", "waitress", "reception", "friendly", "rude", "polite", "helpful", "attentive", "unprofessional"],
        "quality_and_taste": ["quality", "food", "taste", "delicious", "fresh", "bland", "flavor", "authentic", "dish", "meal", "drink", "coffee"],
        "wait_time": ["wait", "fast", "slow", "delay", "quick", "hour", "minutes", "prompt", "long", "hurried", "queue"],
        "pricing_and_value": ["price", "cost", "value", "expensive", "cheap", "affordable", "overpriced", "worth", "bill", "charge"],
        "cleanliness_and_ambience": ["clean", "dirty", "atmosphere", "vibe", "music", "noise", "loud", "cozy", "hygiene", "restroom", "decor"],
        "location_and_parking": ["parking", "lot", "location", "easy to find", "accessible", "valet", "space", "downtown"]
    }

    POSITIVE_WORDS = {
        "great", "excellent", "amazing", "good", "love", "loved", "best", "awesome",
        "friendly", "delicious", "clean", "fresh", "helpful", "perfect", "fantastic",
        "superb", "fast", "affordable", "recommended", "wonderful", "top", "prompt"
    }

    NEGATIVE_WORDS = {
        "terrible", "horrible", "bad", "worst", "rude", "poor", "slow", "dirty",
        "disappointed", "disappointing", "bland", "overpriced", "expensive", "never",
        "awful", "cold", "unfriendly", "waste", "unacceptable", "mistake", "delay"
    }

    @classmethod
    def analyze_single_review(cls, text, rating):
        """
        Analyze a single review: calculate sentiment score (-1.0 to 1.0),
        identify mentioned aspects, and categorize sentiment label.
        """
        if not text:
            # Fall back to rating
            if rating >= 4:
                return {"sentiment_label": "Positive", "sentiment_score": 0.8, "aspects": {}}
            elif rating == 3:
                return {"sentiment_label": "Neutral", "sentiment_score": 0.0, "aspects": {}}
            else:
                return {"sentiment_label": "Negative", "sentiment_score": -0.8, "aspects": {}}

        text_lower = text.lower()
        words = set(re.findall(r'\b[a-z]{3,}\b', text_lower))
        
        pos_count = len(words.intersection(cls.POSITIVE_WORDS))
        neg_count = len(words.intersection(cls.NEGATIVE_WORDS))
        
        # Rating baseline (-1.0 to 1.0)
        rating_score = (rating - 3) / 2.0
        
        # Word balance
        total_sentiment_words = pos_count + neg_count
        if total_sentiment_words > 0:
            text_score = (pos_count - neg_count) / total_sentiment_words
            combined_score = round(0.4 * rating_score + 0.6 * text_score, 2)
        else:
            combined_score = round(rating_score, 2)
            
        combined_score = max(-1.0, min(1.0, combined_score))
        
        if combined_score >= 0.25:
            sentiment_label = "Positive"
        elif combined_score <= -0.25:
            sentiment_label = "Negative"
        else:
            sentiment_label = "Neutral"

        # Aspect extraction
        aspects = {}
        for aspect, kws in cls.ASPECT_KEYWORDS.items():
            found_kws = [kw for kw in kws if kw in text_lower]
            if found_kws:
                aspect_sentiment = "Positive" if combined_score > 0 else ("Negative" if combined_score < 0 else "Neutral")
                aspects[aspect] = {
                    "mentioned": True,
                    "sentiment": aspect_sentiment,
                    "matched_keywords": found_kws
                }

        return {
            "sentiment_label": sentiment_label,
            "sentiment_score": combined_score,
            "aspects": aspects
        }

    @classmethod
    def generate_aggregated_analysis(cls, business_info, reviews):
        """
        Compute comprehensive dashboard-ready analytics across all reviews.
        """
        total_reviews = len(reviews)
        if total_reviews == 0:
            return {
                "business_name": business_info.get("name"),
                "total_reviews_analyzed": 0,
                "average_rating": business_info.get("rating", 0),
                "sentiment_distribution": {"positive": 0, "neutral": 0, "negative": 0},
                "rating_distribution": {1: 0, 2: 0, 3: 0, 4: 0, 5: 0},
                "aspect_breakdown": {},
                "top_keywords": [],
                "actionable_recommendations": ["Gather more reviews to generate actionable statistical insights."],
                "reply_templates": []
            }

        rating_dist = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
        sentiment_dist = {"positive": 0, "neutral": 0, "negative": 0}
        aspect_stats = {}
        keyword_freq = {}
        
        for rev in reviews:
            r = int(rev.get("rating", 3))
            rating_dist[r] = rating_dist.get(r, 0) + 1
            
            s_label = rev.get("sentiment_label", "Neutral").lower()
            if s_label in sentiment_dist:
                sentiment_dist[s_label] += 1
            
            # Aspects
            aspects = rev.get("aspects", {})
            if isinstance(aspects, str):
                import json
                try:
                    aspects = json.loads(aspects)
                except:
                    aspects = {}
            for aspect, val in aspects.items():
                if aspect not in aspect_stats:
                    aspect_stats[aspect] = {"positive": 0, "negative": 0, "total": 0}
                aspect_stats[aspect]["total"] += 1
                if val.get("sentiment") == "Positive":
                    aspect_stats[aspect]["positive"] += 1
                elif val.get("sentiment") == "Negative":
                    aspect_stats[aspect]["negative"] += 1

            # Keywords
            text = (rev.get("text") or "").lower()
            words = re.findall(r'\b[a-z]{4,}\b', text)
            for w in words:
                if w not in ["this", "that", "with", "from", "they", "there", "their", "have", "were", "been", "very", "about"]:
                    keyword_freq[w] = keyword_freq.get(w, 0) + 1

        top_keywords = sorted(keyword_freq.items(), key=lambda x: x[1], reverse=True)[:10]
        
        # Recommendations
        recommendations = []
        if sentiment_dist["negative"] / total_reviews > 0.2:
            recommendations.append("Priority Attention: Over 20% of analyzed reviews express negative sentiment.")
        
        # Check aspect weaknesses
        for aspect, stats in aspect_stats.items():
            if stats["total"] >= 2 and stats["negative"] > stats["positive"]:
                clean_name = aspect.replace("_", " ").title()
                recommendations.append(f"Improve {clean_name}: Negative mentions exceed positive feedback in this category.")
            elif stats["total"] >= 2 and stats["positive"] >= stats["negative"] * 2:
                clean_name = aspect.replace("_", " ").title()
                recommendations.append(f"Highlight {clean_name}: Consistently praised as a key business differentiator.")

        if not recommendations:
            recommendations.append("Maintain high service standards and actively solicit verified customer reviews.")
            recommendations.append("Continue acknowledging both positive feedback and constructive critiques.")

        # Suggested reply templates
        reply_templates = [
            {
                "type": "5-Star Praise",
                "template": f"Thank you so much for the wonderful 5-star review! The entire team at {business_info.get('name', 'our business')} is thrilled you enjoyed your experience. We look forward to welcoming you back soon!"
            },
            {
                "type": "Constructive / Critical",
                "template": f"Dear customer, thank you for sharing your candid feedback. We sincerely apologize that your visit did not meet your expectations. We take this seriously and would love the chance to make it right. Please contact us directly at {business_info.get('phone_number') or 'our management email'}."
            },
            {
                "type": "Neutral Visit",
                "template": f"Thank you for visiting {business_info.get('name', 'our business')} and sharing your thoughts. We're continuously working to elevate our customer experience and hope to earn a 5-star rating on your next visit!"
            }
        ]

        return {
            "business_name": business_info.get("name"),
            "total_reviews_analyzed": total_reviews,
            "average_rating": round(sum(k * v for k, v in rating_dist.items()) / total_reviews, 2),
            "sentiment_distribution": {
                "positive": sentiment_dist["positive"],
                "neutral": sentiment_dist["neutral"],
                "negative": sentiment_dist["negative"],
                "positive_percentage": round((sentiment_dist["positive"] / total_reviews) * 100, 1),
                "negative_percentage": round((sentiment_dist["negative"] / total_reviews) * 100, 1),
            },
            "rating_distribution": rating_dist,
            "aspect_breakdown": aspect_stats,
            "top_keywords": [{"keyword": kw, "count": count} for kw, count in top_keywords],
            "actionable_recommendations": recommendations,
            "reply_templates": reply_templates
        }
