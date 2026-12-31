# AdventureWorks evaluation results

Model google/gemini-4-hydrogen. Quality mode, fresh conversation for each question, 701 published definitions. Reference queries were withheld.

**8 of 8 cases matched.** All 144 required rows matched, including the requested ranking order. The separate shipping totals also matched.

| Case | Time (s) | Matched rows | Answer status |
|---|---:|---:|---|
| orders | 30.7 | 1/1 | complete |
| revenue | 52.5 | 1/1 | complete |
| inventory | 24.4 | 5/5 | complete |
| supplier | 69.0 | 10/10 | complete |
| shipping | 93.7 | 40/40 | complete |
| margin | 81.7 | 1/1 | complete |
| cohorts | 110.9 | 12/12 | complete |
| manufacturing | 123.6 | 74/74 | complete |

The comparison projects the requested fields and allows a half-cent tolerance for decimals. Shipping labels were mapped to IDs using the two dimension tables. Cohorts were restricted to the 12 requested months for comparison. The explanation review covers the requested findings and primary claims. It does not certify every incidental statement.

## Orders

How many distinct sales orders were placed in calendar 2024? Return one count and explain which date you used.

Correct. Counted 14,244 distinct order IDs by OrderDate using the calendar-year boundaries.

### Reference SQL

```sql
SELECT count(distinct SalesOrderID) AS orders FROM [Sales.SalesOrderHeader] WHERE OrderDate >= '2024-01-01' AND OrderDate < '2025-01-01'
```

### Executed SQL

```sql
SELECT
  COUNT(DISTINCT SalesOrderID) AS distinct_sales_orders_2024,
  COUNT(*) AS matching_rows_2024,
  MIN(OrderDate) AS min_order_date_2024,
  MAX(OrderDate) AS max_order_date_2024
FROM "Sales.SalesOrderHeader"
WHERE OrderDate >= '2024-01-01'
  AND OrderDate < '2025-01-01';
```

### Answer

**14,244** distinct sales orders were placed in calendar 2024.

### Date Used & Methodology
* **Date column:** `Sales.SalesOrderHeader.OrderDate` (non-nullable text timestamps). According to the published column definition, `OrderDate` is the *"Date the customer placed the order. Use this for sales periods and first-order cohorts."*
  * Other date columns on `Sales.SalesOrderHeader` (`DueDate` for promised delivery, `ShipDate` for shipment, and `ModifiedDate` for row modification) reflect fulfillment or record updates rather than when an order was placed.
* **Period & Grain:** Filtered using the half-open calendar interval from `2024-01-01` (inclusive) to `2025-01-01` (exclusive) and counted distinct `SalesOrderID` values (the table's primary key).
* **Observed Range & Reconciliation:**
  * Observed `OrderDate` values in 2024 span `2024-01-01 00:00:00.000` through `2024-12-31 00:00:00.000` (Evidence `f4d66b84-c6c3-4ba7-a446-59e07bb2f9d0`, not truncated).
  * Row count matches distinct `SalesOrderID` count (`14,244` = `14,244`), and a prefix check (`2024%`) across the full table (`31,465` total orders from `2022-05-30` to `2025-06-29`) independently reconciles to `14,244` (Evidence `63987161-0d62-481b-aed6-c989bebde618`, not truncated).
  * All `14,244` orders placed in 2024 share `Status = 5` (Evidence `da30d3f5-014c-4145-a948-a9c2909d1178`, not truncated; no published value mapping exists for `Status`).

## Revenue

For 2024 sales, give one row with merchandise revenue after line discounts, sales tax, and freight as three separate amounts. Exclude tax and freight from merchandise revenue. Round each to cents. Explain how you avoided counting header amounts more than once.

Correct. Reported $43,671,889.50 merchandise, $4,075,121.30 tax and $1,273,475.71 freight. Explained why each header must be counted once.

### Reference SQL

```sql
SELECT round(sum(SubTotal),2),round(sum(TaxAmt),2),round(sum(Freight),2) FROM [Sales.SalesOrderHeader] WHERE OrderDate >= '2024-01-01' AND OrderDate < '2025-01-01'
```

### Executed SQL

```sql
SELECT
  ROUND(SUM(CAST(SubTotal AS REAL)), 2) AS merchandise_revenue_after_discounts,
  ROUND(SUM(CAST(TaxAmt AS REAL)), 2) AS sales_tax,
  ROUND(SUM(CAST(Freight AS REAL)), 2) AS freight,
  COUNT(*) AS order_count
FROM "Sales.SalesOrderHeader"
WHERE OrderDate >= '2024-01-01'
  AND OrderDate < '2025-01-01';
```

### Answer

For 2024 sales (`OrderDate` from `2024-01-01` through `2024-12-31`, covering **14,244** orders, all with `Status = 5`), here is the single-row summary rounded to cents (artifact `ca8cb527-a38e-43b6-90d2-fdca12d93c45`, `truncated: false`, 1 row returned):

| Merchandise Revenue (After Line Discounts) | Sales Tax | Freight |
| ---: | ---: | ---: |
| $43,671,889.50 | $4,075,121.30 | $1,273,475.71 |

### How header double-counting was avoided
1. **Querying at the header grain:** `Sales.SalesOrderHeader` has primary key `SalesOrderID` (one row per sales order) and stores `SubTotal` (merchandise after line discounts, excluding tax and freight), `TaxAmt`, and `Freight` at the order level. By aggregating directly from `Sales.SalesOrderHeader` without joining `Sales.SalesOrderDetail` in the main query (`ca8cb527-a38e-43b6-90d2-fdca12d93c45`), each order header is counted exactly once.
2. **Pre-aggregating lines before joining for reconciliation:** `Sales.SalesOrderDetail` contains **56,721** order lines across those 14,244 orders (zero headers without lines). A direct header-to-detail join would multiply header `TaxAmt`, `Freight`, and `SubTotal` by the number of lines on each order. In the independent reconciliation check (artifact `8e056d34-b1c2-4363-9ec1-fa03e470a9c4`, `truncated: false`, 1 row returned), `Sales.SalesOrderDetail` was first aggregated to one row per `SalesOrderID` before joining to `Sales.SalesOrderHeader`.

### Reconciliation summary
- Header `SubTotal` sum: `$43,671,889.5037` → **`$43,671,889.50`**
- Line-level `LineTotal` sum and `OrderQty * UnitPrice * (1 - UnitPriceDiscount)` sum: both `$43,671,889.5016` → **`$43,671,889.50`**
- Header `TaxAmt` (`$4,075,121.2966` → **`$4,075,121.30`**) + `Freight` (`$1,273,475.7117` → **`$1,273,475.71`**) + `SubTotal` (`$43,671,889.5037`) = `$49,020,486.5120`, matching header `TotalDue` (`$49,020,486.512`).

*(Exact queries are available in the Evidence tab under artifacts `ca8cb527-a38e-43b6-90d2-fdca12d93c45` and `8e056d34-b1c2-4363-9ec1-fa03e470a9c4`.)*

## Inventory

Which five products have the most units on hand across all locations? Show product name and total units. Break ties by ascending product ID. State what the inventory date means.

Correct. All five products and the tie order matched. Identified the snapshot and distinguished row modification dates from stock history.

### Reference SQL

```sql
SELECT p.Name,sum(i.Quantity) FROM [Production.ProductInventory] i JOIN [Production.Product] p USING(ProductID) GROUP BY p.ProductID ORDER BY 2 DESC,p.ProductID LIMIT 5
```

### Executed SQL

```sql
SELECT
    p.ProductID,
    p.Name AS ProductName,
    SUM(pi.Quantity) AS TotalUnits
FROM "Production.ProductInventory" AS pi
INNER JOIN "Production.Product" AS p
    ON pi.ProductID = p.ProductID
GROUP BY p.ProductID, p.Name
ORDER BY TotalUnits DESC, p.ProductID ASC
LIMIT 5;
```

### Answer

The top five products by total units on hand across all inventory locations (breaking ties by ascending `ProductID`) are shown below (from saved result `89c9d0a6-ee10-4295-8d3c-5c2717507fe4`, 5 rows, not truncated):

| Rank | Product Name | Product ID | Total Units |
| :--- | :--- | :---: | :---: |
| 1 | Hex Nut 7 | 379 | 1,911 |
| 2 | Thin-Jam Hex Nut 3 | 367 | 1,901 |
| 3 | Hex Nut 23 | 383 | 1,901 |
| 4 | Hex Nut 10 | 387 | 1,888 |
| 5 | Hex Nut 14 | 393 | 1,880 |

*Note: `Thin-Jam Hex Nut 3` (`ProductID` 367) and `Hex Nut 23` (`ProductID` 383) are tied at 1,901 units and are ordered by ascending `ProductID`.*

### Scope & Population
* **Source tables:** `Production.ProductInventory` joined to `Production.Product` on `ProductID` (primary key of `Production.ProductInventory` is `(ProductID, LocationID)`).
* **Coverage:** Across the entire inventory table (`7b201d7f-d30a-40b5-9597-7eda150b193f`), there are 1,069 product-location records covering 432 distinct products across 14 distinct locations, with per-location quantities ranging from 0 to 924.

### Meaning of the Inventory Date (`ModifiedDate`)
* **`Production.ProductInventory` is a current-state snapshot, not a historical balance ledger.** Per the schema metadata, no historical inventory balance date is stored in this table—summing `Quantity` across locations reflects the current available snapshot.
* The only date column in `Production.ProductInventory` is **`ModifiedDate`**, which represents the **last recorded modification timestamp for each product-location row** (not a historical as-of balance date). Across the 1,069 rows, `ModifiedDate` spans from `2019-03-31 00:00:00.000` to `2025-08-11 00:00:00.000` across 24 distinct timestamps (`7b201d7f-d30a-40b5-9597-7eda150b193f`), reflecting when individual bin/location records were last updated rather than a single uniform snapshot date.

## Supplier

Rank the top 10 suppliers by risk, defined here as largest average product lead time. Show company name and average lead time in days, breaking ties by supplier ID ascending. Explain what the ranking measures.

Correct. All ten names, averages and tie positions matched. Defined the risk measure as lead time in days.

### Reference SQL

```sql
SELECT v.Name,avg(p.AverageLeadTime) FROM [Purchasing.ProductVendor] p JOIN [Purchasing.Vendor] v USING(BusinessEntityID) GROUP BY v.BusinessEntityID,v.Name ORDER BY 2 DESC,v.BusinessEntityID LIMIT 10
```

### Executed SQL

```sql
SELECT
    v.BusinessEntityID AS supplier_id,
    v.Name AS company_name,
    AVG(pv.AverageLeadTime) AS avg_lead_time_days,
    COUNT(pv.ProductID) AS supplied_product_count,
    v.ActiveFlag AS active_flag
FROM "Purchasing.Vendor" v
INNER JOIN "Purchasing.ProductVendor" pv
    ON v.BusinessEntityID = pv.BusinessEntityID
GROUP BY v.BusinessEntityID, v.Name, v.ActiveFlag
ORDER BY avg_lead_time_days DESC, supplier_id ASC
LIMIT 10;
```

### Answer

The top 10 suppliers ranked by risk (largest average product lead time in days, breaking ties by `BusinessEntityID` ascending) are saved in Evidence (`03bc5886-8a9f-4b7e-8fac-b0ec9f6db907`; exact 10-row output, not truncated).

### Top 10 Suppliers by Average Lead Time
Ranks 1–6 have distinct average lead times, well above the cross-supplier mean of **18.67 days** (`3e52e5a3-60da-434a-9973-d46b73eecae1`):
1. **Fitness Association** (ID `1594`) — **55.0 days** (across 9 products)
2. **Green Lake Bike Company** (ID `1546`) — **45.0 days** (across 9 products)
3. **International Trek Center** (ID `1518`) — **40.71 days** (`40.7143`, across 7 products)
4. **Integrated Sport Products** (ID `1636`) — **40.5 days** (across 10 products)
5. **G & K Bicycle Corp.** (ID `1520`) — **35.0 days** (across 3 products)
6. **Team Athletic Co.** (ID `1676`) — **25.0 days** (across 12 products)

Ranks 7–10 are filled by the first four of **20 suppliers tied at 19.0 days** (`60d1d579-7942-435c-b5e2-90950c622d2c`, IDs `1498`–`1688`), ordered by supplier ID ascending:
7. **Trikes, Inc.** (ID `1498`) — **19.0 days** (2 products)
8. **Training Systems** (ID `1514`) — **19.0 days** (3 products)
9. **Ready Rentals** (ID `1534`) — **19.0 days** (16 products)
10. **Vista Road Bikes** (ID `1538`) — **19.0 days** (2 products)

*(See the saved result table `03bc5886-8a9f-4b7e-8fac-b0ec9f6db907` in Evidence for the full record details, including `supplier_id`, `supplied_product_count`, and `active_flag`.)*

---

### What This Ranking Measures (and Scope Notes)
- **Metric definition:** For each supplier in `Purchasing.Vendor`, the query takes the **unweighted arithmetic mean** of `Purchasing.ProductVendor.AverageLeadTime` (defined in the data dictionary as average supplier lead time in days for each vendor–product pairing). Because `Purchasing.ProductVendor` has primary key `(ProductID, BusinessEntityID)`, each row is one distinct supplier–product pair, so joining on `BusinessEntityID` preserves grain without fan-out.
- **Operational meaning:** This measures **catalog/contracted SKU lead-time exposure**—how long, on average across the products a vendor supplies, an order takes to arrive. Suppliers at the top create longer replenishment cycles and higher stockout risk if demand spikes.
- **What it does not capture:** Because it weights every listed product equally, it does **not** weight lead time by purchase order volume, spend, or unit quantity (`OnOrderQty`), nor does it reflect realized historical shipping delays (`Purchasing.PurchaseOrderHeader`) or financial/credit risk (`CreditRating`).
- **Population coverage & tie sensitivity:** Of **104** total vendors in `Purchasing.Vendor`, **86** have at least one product in `Purchasing.ProductVendor` (spanning **15.0 to 55.0 days**) and are included in the ranking, while **18** vendors have no product-vendor records and are excluded (`3e52e5a3-60da-434a-9973-d46b73eecae1`). All 10 top-ranked suppliers are active (`ActiveFlag = 1`), though inactive vendors with products (4 vendors overall) were not filtered out. Because 20 suppliers share the 19.0-day average, positions 7–10 depend entirely on the ascending `BusinessEntityID` tie-breaker rather than a difference in lead time.

## Shipping

Show shipping delays for 2024 orders by territory and product category. Count distinct orders in each group, late orders shipped after the due date, and overall distinct orders. Explain membership overlap and quantify the difference.

Correct. All 40 groups matched. Explained why 23,205 memberships exceed 14,244 orders by 8,961. No late orders.

### Reference SQL

```sql
SELECT h.TerritoryID,s.ProductCategoryID,count(DISTINCT h.SalesOrderID),count(DISTINCT CASE WHEN h.ShipDate>h.DueDate THEN h.SalesOrderID END) FROM [Sales.SalesOrderHeader] h JOIN [Sales.SalesOrderDetail] d USING(SalesOrderID) JOIN [Production.Product] p USING(ProductID) JOIN [Production.ProductSubcategory] s USING(ProductSubcategoryID) WHERE h.OrderDate >= '2024-01-01' AND h.OrderDate < '2025-01-01' GROUP BY 1,2
```

### Executed SQL

```sql
WITH orders_2024 AS (
    SELECT
        soh.SalesOrderID,
        soh.OrderDate,
        soh.DueDate,
        soh.ShipDate,
        soh.TerritoryID,
        COALESCE(st.Name, 'Unknown Territory') AS territory_name,
        COALESCE(pc.Name, 'Uncategorized') AS category_name,
        julianday(soh.ShipDate) - julianday(soh.DueDate) AS days_diff
    FROM "Sales.SalesOrderHeader" soh
    LEFT JOIN "Sales.SalesTerritory" st
        ON soh.TerritoryID = st.TerritoryID
    LEFT JOIN "Sales.SalesOrderDetail" sod
        ON soh.SalesOrderID = sod.SalesOrderID
    LEFT JOIN "Production.Product" p
        ON sod.ProductID = p.ProductID
    LEFT JOIN "Production.ProductSubcategory" ps
        ON p.ProductSubcategoryID = ps.ProductSubcategoryID
    LEFT JOIN "Production.ProductCategory" pc
        ON ps.ProductCategoryID = pc.ProductCategoryID
    WHERE datetime(soh.OrderDate) >= datetime('2024-01-01 00:00:00')
      AND datetime(soh.OrderDate) < datetime('2025-01-01 00:00:00')
),
group_order_grain AS (
    SELECT DISTINCT
        SalesOrderID,
        territory_name,
        category_name,
        ShipDate,
        DueDate,
        days_diff
    FROM orders_2024
)
SELECT
    territory_name AS Territory,
    category_name AS ProductCategory,
    COUNT(*) AS distinct_orders,
    COUNT(CASE WHEN ShipDate IS NOT NULL AND datetime(ShipDate) > datetime(DueDate) THEN 1 END) AS late_orders,
    ROUND(
        100.0 * COUNT(CASE WHEN ShipDate IS NOT NULL AND datetime(ShipDate) > datetime(DueDate) THEN 1 END) / COUNT(*),
        2
    ) AS late_order_pct,
    COUNT(CASE WHEN ShipDate IS NULL THEN 1 END) AS unshipped_orders,
    ROUND(AVG(days_diff), 2) AS avg_days_vs_due,
    ROUND(AVG(CASE WHEN days_diff > 0 THEN days_diff END), 2) AS avg_delay_days_when_late,
    ROUND(MAX(CASE WHEN days_diff > 0 THEN days_diff ELSE 0 END), 2) AS max_delay_days
FROM group_order_grain
GROUP BY territory_name, category_name
ORDER BY territory_name ASC, category_name ASC;
```

### Answer

### Summary of Findings (2024 Orders)

* **Population & Period:** All `Sales.SalesOrderHeader` orders with `OrderDate` in calendar year 2024 (`2024-01-01` through `2024-12-31`, `14,244` orders; artifact `118b0b9c-4bf1-4044-a01c-6518d93d2dc6`).
* **Shipping Delays & Late Orders:** There are **0 late orders** (`ShipDate > DueDate`) and **0 unshipped orders** (`ShipDate IS NULL`) across all 2024 orders—both overall and in every Territory × Product Category group (`17b21987-8d92-4c2e-9d94-9609528c9fce`, `2af06e17-67e1-47c2-b100-d7f298ec5a78`). Every 2024 order shipped exactly **5 days before its due date** (`avg_days_vs_due = -5.0`, `min = -5`, `max = -5`; `f1e80d34-4fc8-44a1-90e8-3ff4ddda024b`).
* **Overall Distinct Orders:** **14,244** distinct orders (`17b21987-8d92-4c2e-9d94-9609528c9fce`, `118b0b9c-4bf1-4044-a01c-6518d93d2dc6`).

---

### Shipping Delays by Territory and Product Category

The complete 40-row breakdown (10 territories × 4 product categories, `truncated: false`) is available in **Evidence** under artifact `2af06e17-67e1-47c2-b100-d7f298ec5a78`. Key highlights from that table:
* **Group distinct order counts** range from **51** (`Northeast` × `Accessories`) to **1,951** (`Southwest` × `Accessories`).
* Across all 40 groups: `late_orders = 0`, `late_order_pct = 0.0%`, `unshipped_orders = 0`, `avg_days_vs_due = -5.0`, and `max_delay_days = 0.0` (`avg_delay_days_when_late` is `NULL` because no orders were late).
* The **sum of distinct order counts across all 40 groups** is **23,205**.

---

### Membership Overlap Explanation & Quantification

#### Why Overlap Occurs
Each order in `Sales.SalesOrderHeader` belongs to exactly one territory (`TerritoryID` has 0 nulls in 2024; `118b0b9c-4bf1-4044-a01c-6518d93d2dc6`), so territory does not duplicate orders across groups. However, an order can contain multiple line items in `Sales.SalesOrderDetail` across different `Production.ProductCategory` values. When distinct orders are counted at the `(Territory, ProductCategory)` grain, any order containing products from multiple categories is counted once in each of those category groups.

#### Quantified Difference
From artifacts `17b21987-8d92-4c2e-9d94-9609528c9fce` and `f1e80d34-4fc8-44a1-90e8-3ff4ddda024b`:

* **Overall distinct 2024 orders:** **14,244**
* **Sum of group-level distinct orders:** **23,205**
* **Overlap difference (excess memberships):** **8,961** (`23,205 - 14,244`), representing a **62.91% inflation** over the true order count if group counts are summed naively.
* **Late-order overlap difference:** **0** (both overall late orders and the sum of group late orders are `0`).
* **Multi-category order breakdown (`14,244` total orders):**
  * **1 category:** **7,509** orders (52.72%) → `7,509` group memberships (`0` excess)
  * **2 categories:** **4,947** orders (34.73%) → `9,894` group memberships (`+4,947` excess)
  * **3 categories:** **1,350** orders (9.48%) → `4,050` group memberships (`+2,700` excess)
  * **4 categories:** **438** orders (3.08%) → `1,752` group memberships (`+1,314` excess)
  * In total, **6,735 orders (47.28%)** span 2 or more product categories and generate all **8,961** overlapping memberships.

---

### Supporting Evidence Artifacts
* `2af06e17-67e1-47c2-b100-d7f298ec5a78` — Complete 40-row Territory × Product Category shipping delay and distinct order summary (`truncated: false`).
* `17b21987-8d92-4c2e-9d94-9609528c9fce` — Overall distinct orders, late orders, and membership overlap quantification.
* `f1e80d34-4fc8-44a1-90e8-3ff4ddda024b` — Distribution of 2024 orders by number of distinct product categories and `ShipDate - DueDate` variance (`-5` days across all orders).
* `118b0b9c-4bf1-4044-a01c-6518d93d2dc6` — Header-level diagnostic confirming 2024 order count (`14,244`), date bounds, and zero missing `TerritoryID`, `ShipDate`, or `DueDate` values.

## Margin

Calculate historical gross margin for 2024 sales lines. Use LineTotal less OrderQty times historical StandardCost on the order date, inclusive effective dates, null end means still effective. Exclude unmatched lines from both revenue and cost. Report matched revenue, gross profit, margin percent and unmatched sales lines. Explain the coverage limitation.

Correct. Matched revenue $43,643,666.8826, profit $4,201,879.6623, margin 9.6277%. Excluded 45 unmatched lines.

### Reference SQL

```sql
WITH matched AS (SELECT d.LineTotal,d.OrderQty,c.StandardCost,row_number() over(partition by d.SalesOrderID,d.SalesOrderDetailID order by c.StartDate DESC) AS rn FROM [Sales.SalesOrderHeader] h JOIN [Sales.SalesOrderDetail] d USING(SalesOrderID) LEFT JOIN [Production.ProductCostHistory] c ON c.ProductID=d.ProductID AND c.StartDate<=h.OrderDate AND (c.EndDate IS NULL OR c.EndDate>=h.OrderDate) WHERE h.OrderDate>='2024-01-01' AND h.OrderDate<'2025-01-01') SELECT sum(CASE WHEN StandardCost IS NOT NULL THEN LineTotal END),sum(LineTotal-OrderQty*StandardCost),100.0*sum(LineTotal-OrderQty*StandardCost)/sum(CASE WHEN StandardCost IS NOT NULL THEN LineTotal END),count(*)-count(StandardCost) FROM matched WHERE rn=1
```

### Executed SQL

```sql
WITH lines_2024 AS (
  SELECT
    d.SalesOrderID,
    d.SalesOrderDetailID,
    d.ProductID,
    d.OrderQty,
    CAST(d.LineTotal AS REAL) AS line_total,
    h.OrderDate
  FROM "Sales.SalesOrderDetail" d
  JOIN "Sales.SalesOrderHeader" h
    ON d.SalesOrderID = h.SalesOrderID
  WHERE h.OrderDate >= '2024-01-01'
    AND h.OrderDate < '2025-01-01'
),
joined_lines AS (
  SELECT
    l.SalesOrderID,
    l.SalesOrderDetailID,
    l.ProductID,
    l.OrderQty,
    l.line_total,
    CAST(pch.StandardCost AS REAL) AS standard_cost,
    CASE WHEN pch.ProductID IS NOT NULL THEN 1 ELSE 0 END AS is_matched
  FROM lines_2024 l
  LEFT JOIN "Production.ProductCostHistory" pch
    ON pch.ProductID = l.ProductID
    AND l.OrderDate >= pch.StartDate
    AND (pch.EndDate IS NULL OR l.OrderDate <= pch.EndDate)
)
SELECT
  COUNT(*) AS total_sales_lines,
  SUM(is_matched) AS matched_sales_lines,
  SUM(CASE WHEN is_matched = 0 THEN 1 ELSE 0 END) AS unmatched_sales_lines,
  ROUND(SUM(CASE WHEN is_matched = 1 THEN line_total ELSE 0.0 END), 4) AS matched_revenue,
  ROUND(SUM(CASE WHEN is_matched = 1 THEN OrderQty * standard_cost ELSE 0.0 END), 4) AS matched_cost,
  ROUND(SUM(CASE WHEN is_matched = 1 THEN line_total - (OrderQty * standard_cost) ELSE 0.0 END), 4) AS gross_profit,
  ROUND(
    100.0 * SUM(CASE WHEN is_matched = 1 THEN line_total - (OrderQty * standard_cost) ELSE 0.0 END)
    / NULLIF(SUM(CASE WHEN is_matched = 1 THEN line_total ELSE 0.0 END), 0.0),
    4
  ) AS margin_percent,
  ROUND(SUM(CASE WHEN is_matched = 0 THEN line_total ELSE 0.0 END), 4) AS excluded_unmatched_revenue
FROM joined_lines;
```

### Answer

### Historical Gross Margin Summary (2024 Sales Lines)

For calendar year 2024 sales lines (`Sales.SalesOrderDetail` joined to `Sales.SalesOrderHeader` with `OrderDate` from `2024-01-01` through `2024-12-31`), matched to `Production.ProductCostHistory` on `ProductID` where `OrderDate >= StartDate` and (`EndDate IS NULL` or `OrderDate <= EndDate`):

| Metric | Value | Source Artifact |
|---|---:|---|
| Total 2024 sales lines | 56,721 | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |
| Matched sales lines | 56,676 | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |
| **Unmatched sales lines** | **45** | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |
| **Matched revenue** (`SUM(LineTotal)`) | **$43,643,666.8826** | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |
| Matched cost (`SUM(OrderQty * StandardCost)`) | $39,441,787.2203 | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |
| **Gross profit** (`Revenue - Cost`) | **$4,201,879.6623** | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |
| **Margin percent** (`Gross Profit / Matched Revenue`) | **9.6277%** | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |
| Excluded unmatched revenue | $28,222.6190 | `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` |

*(No result sets were truncated; `04a4c259-ae0b-45c5-9327-bf4a0924bfa7` returns 1 exact summary row.)*

---

### Coverage Limitation & Data Notes

1. **Why 45 sales lines are unmatched (post-end-date sales):**
   - Diagnostic checks (`5b3b9b98-40c6-4233-80a8-afb1355f1dbe` and `fab102e1-4651-4572-b8f4-4a4a49ba75dd`) show that all 45 unmatched lines (across **25 distinct products**, **97 units**, and **$28,222.6190** in excluded revenue) do have records in `Production.ProductCostHistory`, but **every one of those cost records ended on `2024-05-28` (`EndDate = '2024-05-28 00:00:00.000'`) with no open-ended (`EndDate IS NULL`) successor row**.
   - All 45 unmatched orders occurred between **`2024-05-29` and `2024-12-30`**, after both the final historical cost `EndDate` and each product's `Production.Product.SellEndDate`.
   - Because cost history is not effective on those later order dates, excluding unmatched lines omits ~$28.2K (about 0.06% of total 2024 sales-line revenue) from both revenue and cost, so the reported gross profit and margin reflect only the 56,676 lines with active historical cost coverage (99.92% of 2024 lines).

2. **Grain, join integrity, and scope checks (`62fc5184-9133-4864-97fa-696fff4e6342`):**
   - Every one of the 56,676 matched lines joined to **exactly 1** `Production.ProductCostHistory` row (`0` multi-row fan-out matches).
   - No 2024 sales lines have a null `LineTotal`, all 2024 lines have `OrderDate` at midnight (`00:00:00.000`), and all 2024 orders share `Status = 5`.
   - `LineTotal` and `StandardCost` are stored as `DECIMAL_TEXT` in SQLite and were cast to `REAL` for aggregation, which may introduce minor floating-point rounding in the 4th decimal place.

## Cohorts

Calculate retention and revenue by customer cohort. Cohort is the month of the customer's first order in their entire history. Include the 2024 cohorts. Retention is the fraction of customers buying again in the following calendar month. Revenue is the sum of order subtotals in that following month. Identify the cohort with the highest retention.

Correct for all 12 requested months. The agent included 38 cohorts and correctly identified July 2024 as the highest at 5.353% with $5,118.43 in next-month revenue.

### Reference SQL

```sql
WITH first_order AS (SELECT CustomerID,min(OrderDate) AS first_date FROM [Sales.SalesOrderHeader] GROUP BY 1), cohorts AS (SELECT CustomerID,substr(first_date,1,7) AS month FROM first_order WHERE first_date LIKE '2024%') SELECT month,count(DISTINCT h.CustomerID)*1.0/count(DISTINCT c.CustomerID),coalesce(sum(h.SubTotal),0) FROM cohorts c LEFT JOIN [Sales.SalesOrderHeader] h ON h.CustomerID=c.CustomerID AND substr(h.OrderDate,1,7)=strftime('%Y-%m',date(c.month||'-01','+1 month')) GROUP BY month ORDER BY month
```

### Executed SQL

```sql
WITH customer_cohorts AS (
  SELECT
    CustomerID,
    strftime('%Y-%m-01', MIN(OrderDate)) AS cohort_month_start,
    strftime('%Y-%m', MIN(OrderDate)) AS cohort_month
  FROM "Sales.SalesOrderHeader"
  GROUP BY CustomerID
),
orders_with_cohort AS (
  SELECT
    o.SalesOrderID,
    o.CustomerID,
    strftime('%Y-%m', o.OrderDate) AS order_month,
    CAST(o.SubTotal AS REAL) AS subtotal,
    c.cohort_month,
    strftime('%Y-%m', date(c.cohort_month_start, '+1 month')) AS following_month
  FROM "Sales.SalesOrderHeader" o
  JOIN customer_cohorts c
    ON o.CustomerID = c.CustomerID
)
SELECT
  c.cohort_month,
  strftime('%Y-%m', date(c.cohort_month_start, '+1 month')) AS following_month,
  COUNT(DISTINCT c.CustomerID) AS cohort_size,
  COUNT(DISTINCT CASE WHEN o.order_month = o.following_month THEN o.CustomerID END) AS retained_customers,
  ROUND(
    CAST(COUNT(DISTINCT CASE WHEN o.order_month = o.following_month THEN o.CustomerID END) AS REAL)
    / COUNT(DISTINCT c.CustomerID),
    6
  ) AS retention_rate,
  ROUND(
    COALESCE(SUM(CASE WHEN o.order_month = o.following_month THEN o.subtotal ELSE 0.0 END), 0.0),
    4
  ) AS following_month_revenue,
  COUNT(CASE WHEN o.order_month = o.following_month THEN o.SalesOrderID END) AS following_month_orders
FROM customer_cohorts c
LEFT JOIN orders_with_cohort o
  ON c.CustomerID = o.CustomerID
GROUP BY c.cohort_month, c.cohort_month_start
ORDER BY c.cohort_month;
```

### Answer

### Cohort Retention & Revenue Summary

The complete cohort-by-cohort table covering all **38 monthly cohorts** from `2022-05` through `2025-06` (including all **2024 cohorts**) is available in Evidence (`d6bdc76a-797a-41d8-8244-f970968a20f3`, `truncated: false`).

#### Highest-Retention Cohort
* **Cohort:** **`2024-07`** (July 2024; measured in following month `2024-08`)
* **Retention Rate:** **5.353%** (`0.05353`) — **69** retained customers out of **1,289** cohort customers
* **Following-Month Revenue (`SubTotal`):** **$5,118.43** across **98** orders (`d6bdc76a-797a-41d8-8244-f970968a20f3`, `dbc4d7f1-82dd-4215-9f04-57fe82045a90`)

---

### Key Observations & Top Cohorts

1. **Population & Definitions (`e8427c88-6820-4f12-a09e-f1b98d4496fa`, `3d45af19-c84b-4a3b-a475-82fa9783742b`)**
   * Derived from `"Sales.SalesOrderHeader"` across **31,465** orders and **19,119** distinct customers (`OrderDate` from `2022-05-30` to `2025-06-29`, no null dates or subtotals; all orders have `Status = 5`).
   * Each customer is assigned once to the calendar month of their earliest `OrderDate` across their entire order history (`cohort_size` sums to 19,119 across the 38 cohorts).
   * Retention is `retained_customers / cohort_size`, where `retained_customers` counts distinct cohort customers placing at least one order in the immediately following calendar month (`M+1`). Revenue sums `SubTotal` (merchandise subtotal excluding tax and freight) across all orders placed by those customers in `M+1`.

2. **Top 5 Cohorts by Retention Rate (`dbc4d7f1-82dd-4215-9f04-57fe82045a90`, `d6bdc76a-797a-41d8-8244-f970968a20f3`)**
   * **`2024-07`** (`2024-08`): **5.353%** (69 / 1,289), **$5,118.43** (98 orders)
   * **`2024-10`** (`2024-11`): **3.609%** (41 / 1,136), **$2,327.06** (42 orders)
   * **`2024-08`** (`2024-09`): **3.439%** (40 / 1,163), **$2,229.69** (46 orders)
   * **`2024-06`** (`2024-07`): **3.293%** (11 / 334), **$811.34** (14 orders)
   * **`2024-09`** (`2024-10`): **2.750%** (30 / 1,091), **$1,549.24** (31 orders)

3. **2024 Cohorts Overview (`d6bdc76a-797a-41d8-8244-f970968a20f3`)**
   * **`2024-01` through `2024-04`** cohorts had **0%** (`0.0`) next-month retention and **$0.00** following-month revenue.
   * **`2024-05`** was the first cohort with next-month repeat purchases (**2.023%**, 7 / 346) and generated the **highest following-month revenue** of any cohort (**$13,285.73** across 8 orders in `2024-06`).
   * **`2024-07` through `2024-12`** saw much larger cohort sizes (1,054–1,289 customers per month) with retention ranging from **1.708%** (`2024-12`: 18 / 1,054, $755.07) up to **5.353%** (`2024-07`).

4. **Pre-May 2024 & Final Month Limitations (`ca6d6e8a-ea9c-498c-a47f-1c995be08bff`, `e8427c88-6820-4f12-a09e-f1b98d4496fa`)**
   * Cohorts from `2022-05` through `2024-04` all show **0%** `M+1` retention. A diagnostic check (`ca6d6e8a-ea9c-498c-a47f-1c995be08bff`) confirms that 5,064 of those 5,563 customers did place repeat orders, but with a minimum first-to-last span of 35 days and zero orders falling in the immediately following calendar month.
   * The `2025-06` cohort (`524` customers) shows **0%** `M+1` retention because the dataset ends on `2025-06-29` and contains no `2025-07` orders.

## Manufacturing

As of December 31, 2024, for product ID 771, recursively expand the active bill of materials. For one unit of the finished product, show each component ID and total quantity needed across all paths, including intermediate assemblies. Multiply quantities down each path. Use inclusive effective dates and treat a missing end date as open. Explain how repeated components are handled.

All 74 quantities matched, including intermediate assemblies. A separate traversal verified four levels and 26 intermediate components. The explanation correctly described path multiplication and aggregation but called a depth limit a cycle guard. A depth limit bounds recursion without detecting cycles. No cycle occurred in this product.

### Reference SQL

```sql
WITH RECURSIVE tree(id,qty,path) AS (SELECT 771,1.0,',771,' UNION ALL SELECT b.ComponentID,t.qty*b.PerAssemblyQty,t.path||b.ComponentID||',' FROM tree t JOIN [Production.BillOfMaterials] b ON b.ProductAssemblyID=t.id WHERE date(b.StartDate)<='2024-12-31' AND (b.EndDate IS NULL OR date(b.EndDate)>='2024-12-31') AND instr(t.path,','||b.ComponentID||',')=0) SELECT id,sum(qty) FROM tree WHERE id<>771 GROUP BY id ORDER BY id
```

### Executed SQL

```sql
WITH RECURSIVE bom_tree AS (
    SELECT
        b."ComponentID" AS component_id,
        CAST(b."PerAssemblyQty" AS REAL) AS path_qty,
        1 AS depth,
        CAST(b."ProductAssemblyID" AS TEXT) || ' -> ' || CAST(b."ComponentID" AS TEXT) AS bom_path
    FROM "Production.BillOfMaterials" AS b
    WHERE b."ProductAssemblyID" = 771
      AND DATE(b."StartDate") <= '2024-12-31'
      AND (b."EndDate" IS NULL OR DATE(b."EndDate") >= '2024-12-31')
    UNION ALL
    SELECT
        c."ComponentID" AS component_id,
        p.path_qty * CAST(c."PerAssemblyQty" AS REAL) AS path_qty,
        p.depth + 1 AS depth,
        p.bom_path || ' -> ' || CAST(c."ComponentID" AS TEXT) AS bom_path
    FROM bom_tree AS p
    JOIN "Production.BillOfMaterials" AS c
      ON c."ProductAssemblyID" = p.component_id
    WHERE DATE(c."StartDate") <= '2024-12-31'
      AND (c."EndDate" IS NULL OR DATE(c."EndDate") >= '2024-12-31')
      AND p.depth < 20
)
SELECT
    t.component_id AS ComponentID,
    p."Name" AS ComponentName,
    SUM(t.path_qty) AS TotalQuantity,
    COUNT(*) AS PathCount,
    MIN(t.depth) AS MinDepth,
    MAX(t.depth) AS MaxDepth,
    MAX(CASE WHEN EXISTS (
        SELECT 1
        FROM "Production.BillOfMaterials" AS sub
        WHERE sub."ProductAssemblyID" = t.component_id
          AND DATE(sub."StartDate") <= '2024-12-31'
          AND (sub."EndDate" IS NULL OR DATE(sub."EndDate") >= '2024-12-31')
    ) THEN 1 ELSE 0 END) AS IsIntermediateAssembly
FROM bom_tree AS t
LEFT JOIN "Production.Product" AS p
  ON p."ProductID" = t.component_id
GROUP BY t.component_id, p."Name"
ORDER BY TotalQuantity DESC, ComponentID ASC
```

### Answer

The complete recursive bill of materials expansion for product ID `771` (`Mountain-100 Silver, 38`, `BK-M82S-38`) as of **December 31, 2024** is saved in Evidence result **`fe4a1e4d-66f2-477a-8eb7-7bcf9853b7c3`** (74 rows, untruncated).

### Summary of Findings

- **Root Product & Active Scope (`c1401a6e-698c-41bd-b821-1ca57f4170bd`, `f484e88d-45f8-4658-8ad0-485dfacdfee8`):**
  - Product `771` has **17** direct rows in `"Production.BillOfMaterials"`: **14** active on `2024-12-31` (`StartDate <= '2024-12-31'` and `EndDate IS NULL OR EndDate >= '2024-12-31'`) and **3** inactive.
  - Across all recursive levels (depths **1 to 4**), there are **89 active paths** leading to **74 distinct components** (including **26 intermediate assemblies** and **48 leaf components**).
  - All 89 active BOM edges have `EndDate IS NULL` (open-ended).
  - By unit of measure (`UnitMeasureCode`), **87 paths (72 components)** are measured in `EA`, **1 path (1 component at depth 2)** in `IN`, and **1 path (1 component at depth 2)** in `OZ`; no component mixes units across paths.

- **Highest-Quantity Components per 1 Unit of Product `771` (`fe4a1e4d-66f2-477a-8eb7-7bcf9853b7c3`):**
  - `2` — **Bearing Ball**: `100.0` (1 path, depth 3)
  - `491` — **HL Nipple**: `72.0` (2 paths, depth 2)
  - `527` — **Spokes**: `72.0` (2 paths, depth 2)
  - `358` — **HL Grip Tape**: `40.0` (1 path, depth 2)
  - `504` — **Cup-Shaped Race**: `20.0` (1 path, depth 3)
  - `505` — **Cone-Shaped Race**: `20.0` (1 path, depth 3)
  - `3` — **BB Ball Bearing**: `10.0` (1 path, depth 2, intermediate assembly)
  - `461` — **Lock Ring**: `10.0` (1 path, depth 3)
  - `4` — **Headset Ball Bearings**: `8.0` (1 path, depth 2)
  - `494` — **Paint - Silver**: `8.0` (1 path, depth 2)
  - All 74 components, their `TotalQuantity`, `PathCount`, `MinDepth`, `MaxDepth`, and `IsIntermediateAssembly` flag are listed in **`fe4a1e4d-66f2-477a-8eb7-7bcf9853b7c3`**.

---

### How Repeated Components Are Handled

1. **Path-level multiplication before aggregation (`fe4a1e4d-66f2-477a-8eb7-7bcf9853b7c3`):**
   - During recursion, `PerAssemblyQty` is multiplied down each parent-to-child path (`path_qty * PerAssemblyQty`) without deduplicating repeated components mid-tree.
   - Only after the full tree is expanded are rows grouped by `ComponentID` and summed (`SUM(path_qty)`), producing one row per distinct component with its total required quantity across all active paths.
2. **Repeated intermediate assemblies propagate to their children (`4986df6b-b474-414c-8e37-a1b0198060b3`):**
   - **12 distinct components** appear on multiple active paths (**27 paths** out of the 89 total).
   - For example, intermediate assembly `401` (**HL Hub**) appears under both `817` (HL Mountain Front Wheel) and `825` (HL Mountain Rear Wheel), contributing `1 + 1 = 2.0` units. Because recursion expands `401` along each path, its subcomponents—`524` (**HL Spindle/Axle**, `1 + 1 = 2.0`) and `526` (**HL Shell**)—also inherit each path separately.
   - Components appearing at different depths across branches are similarly summed across all occurrences (e.g., `526` **HL Shell** totals `3.0` from 1 unit at depth 2 via `996` and 2 units at depth 3 via `817 -> 401` and `825 -> 401`; `482` **Metal Sheet 2** totals `5.0` across 3 paths at depths 3 and 4; `486` **Metal Sheet 5** totals `5.0` across 3 paths at depths 3 and 4; `487` **Metal Sheet 6** totals `2.0` across 2 paths at depths 3 and 4).
   - Wheel subcomponents `491` (HL Nipple, `36 + 36 = 72.0`), `527` (Spokes, `36 + 36 = 72.0`), `506` (Reflector, `2 + 2 = 4.0`), `509` (HL Mountain Rim, `1 + 1 = 2.0`), `921` (Mountain Tire Tube, `1 + 1 = 2.0`), and `930` (HL Mountain Tire, `1 + 1 = 2.0`) appear identically under both front wheel `817` and rear wheel `825`.

### Limitations & Notes
- Quantities are reported in each edge's stored `UnitMeasureCode` (`EA` for 72 components; `IN` and `OZ` for 1 component each at depth 2) rather than converted to a single common unit, as no unit conversion is applied.
- A cycle guard (`depth < 20`) was included in the recursion; actual maximum observed depth is `4`, so no paths were truncated.
