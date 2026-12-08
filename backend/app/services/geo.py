import math


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers with a 1.18 road-route factor."""
    earth_radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    straight_km = earth_radius_km * c
    # Apply realistic road-routing factor so regional distances match ground transport
    return round(max(straight_km * 1.18, 4.5), 1)


def estimate_transit_hours(distance_km: float, cold_chain: bool = False) -> float:
    """Estimate ground courier transit duration in hours including dispatch overhead."""
    avg_speed_kmh = 62.0
    dispatch_overhead_hours = 0.65 if cold_chain else 0.4
    return round(dispatch_overhead_hours + (distance_km / avg_speed_kmh), 1)


def estimate_transport_cost_usd(distance_km: float, cold_chain: bool = False) -> float:
    """Simulated medical courier transport cost based on route distance and cold-chain handling."""
    base_dispatch_fee = 85.0 if cold_chain else 45.0
    per_km_rate = 1.65 if cold_chain else 1.10
    return round(base_dispatch_fee + (distance_km * per_km_rate), 2)
