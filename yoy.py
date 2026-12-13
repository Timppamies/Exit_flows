"""Year-on-year comparison by month for the FinBalt ENTSOG apps.

Each month is compared with the same month a year earlier. An incomplete
latest month is compared like-for-like (days 1..N of both months), where N is
the last day that every active ENTSOG series has: the series are published
with different delays, so the newest days are not complete for every point.
"""
from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# A month a year earlier smaller than this (TWh) gives no % change: small or
# negative bases (balances, storage in the off season) give absurd percentages.
YOY_MIN_BASE = 0.05
THIS_YEAR_COLOR = "#2a78d6"
YEAR_EARLIER_COLOR = "#bdbdbd"


def complete_day(raw, last_day):
    """Last day that every series has (series silent for 10+ days are ignored)."""
    series_last = pd.to_datetime(raw.groupby("series")["day"].max()).dt.date
    active = series_last[series_last >= last_day - timedelta(days=10)]
    return min(active.min(), last_day) if len(active) else last_day


def yoy_by_month(daily, months, last_day, cols, overrides=None):
    """daily: DataFrame indexed by ISO day strings, TWh per column.
    overrides: {month: {column: TWh}} manual monthly values (a partial month
    gets the same share of the value as its share of days).
    Returns (current, previous, pct, cutoff); cutoff is the day-of-month the
    latest month is cut at, or None if it is complete."""
    overrides = overrides or {}
    day_month = daily.index.str[:7]
    day_of_month = daily.index.str[8:10].astype(int)
    latest_month = last_day.strftime("%Y-%m")
    cur, prev, cutoff = {}, {}, None

    def month_sum(m, cut):
        mask = (day_month == m) & (day_of_month <= cut)
        if not mask.any():
            return pd.Series(float("nan"), index=cols)
        s = daily[mask][cols].sum()
        days_in = pd.Period(m, freq="M").days_in_month
        for col, value in overrides.get(m, {}).items():
            if col in s.index:
                s[col] = value * min(cut, days_in) / days_in
        return s

    for m in months:
        cut = 31
        if m == latest_month and last_day < pd.Period(m, freq="M").end_time.date():
            cut = cutoff = last_day.day
        cur[m] = month_sum(m, cut)
        prev[m] = month_sum(str(pd.Period(m, freq="M") - 12), cut)
    cur, prev = pd.DataFrame(cur).T, pd.DataFrame(prev).T
    pct = ((cur - prev) / prev * 100).where(prev >= YOY_MIN_BASE)
    return cur, prev, pct, cutoff


def yoy_delta(pct, month, col):
    """Text for st.metric's delta, or None if there is nothing to compare."""
    if month not in pct.index or col not in pct.columns or pd.isna(pct.loc[month, col]):
        return None
    return f"{pct.loc[month, col]:+.0f} % YoY"


def _shade(v, scale):
    """Orange for more than a year earlier, blue for less."""
    if pd.isna(v):
        return ""
    a = min(abs(v) / scale, 1) * 0.55
    rgb = "235,104,52" if v > 0 else "42,120,214"
    return f"background-color: rgba({rgb},{a:.2f})"


def render_yoy(cur, prev, pct, cutoff, complete, latest, cols, key, file_prefix,
               notes=()):
    """The "Year-on-year change by month" section: chart for one column,
    table for all columns, CSV download."""
    st.subheader("Year-on-year change by month")
    choice = st.radio("Show:", cols, horizontal=True, key=f"{key}_col")
    has_prev = prev[cols].notna().any(axis=1)
    if not has_prev.any():
        st.info("No data a year earlier for the months shown.")
        return
    star = {m: m + (" *" if m == latest and cutoff else "") for m in cur.index}
    xs = [star[m] for m in cur.index]
    p = pct[choice]
    fig = go.Figure()
    fig.add_trace(go.Bar(
        x=xs, y=prev[choice], name="Year earlier", marker_color=YEAR_EARLIER_COLOR,
        customdata=[str(pd.Period(m, freq="M") - 12) for m in cur.index],
        hovertemplate="%{customdata}: %{y:.2f} TWh<extra></extra>"))
    fig.add_trace(go.Bar(
        x=xs, y=cur[choice], name="This year", marker_color=THIS_YEAR_COLOR,
        text=[f"{v:+.0f} %" if pd.notna(v) else "" for v in p],
        textposition="outside", cliponaxis=False,
        customdata=list(zip(cur.index, [f"{v:+.1f} %" if pd.notna(v) else "n/a"
                                        for v in p])),
        hovertemplate="%{customdata[0]}: %{y:.2f} TWh (%{customdata[1]})<extra></extra>"))
    fig.update_layout(barmode="group", template="plotly_white", height=440,
                      hovermode="x unified", legend_title_text="",
                      legend=dict(orientation="h", y=1.1, x=0), xaxis_tickangle=-45)
    fig.update_yaxes(title_text=f"{choice}, TWh / month", tickformat=".1f")
    fig.update_xaxes(type="category")
    st.plotly_chart(fig, use_container_width=True)

    mode = st.radio("Table shows:", ["Change (%)", "Change (TWh)"],
                    horizontal=True, key=f"{key}_mode")
    if mode == "Change (%)":
        tab, fmt, scale = pct[cols].copy(), "{:+.0f} %", 25.0
    else:
        tab, fmt, scale = (cur[cols] - prev[cols]).copy(), "{:+.2f}", 0.5
    tab = tab[has_prev]
    tab.index = [star[m] for m in tab.index]
    tab.index.name = "Month"
    styler = tab.style
    style_map = getattr(styler, "map", None) or styler.applymap
    st.dataframe(style_map(lambda v: _shade(v, scale)).format(fmt, na_rep="n/a"),
                 use_container_width=True)

    text = ["Each month is compared with the same month a year earlier."]
    if cutoff:
        text.append(f"* {latest} is incomplete: days 1–{cutoff} against the same "
                    f"days a year earlier ({complete} is the last day with data for "
                    "every series).")
    text.append(f"% change is n/a when the month a year earlier is below "
                f"{YOY_MIN_BASE} TWh, because a small base gives misleading "
                "percentages.")
    text.extend(notes)
    st.caption(" ".join(text))

    out = pd.concat({"This year (TWh)": cur[cols], "Year earlier (TWh)": prev[cols],
                     "Change (%)": pct[cols]}, axis=1)[has_prev]
    st.download_button(
        "Download YoY CSV 📥",
        out.round(3).to_csv().encode("utf-8"),
        file_name=f"{file_prefix}_yoy_{latest}.csv",
        mime="text/csv",
        key=f"{key}_csv",
    )
