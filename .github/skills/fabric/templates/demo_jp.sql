-- Deterministic Japanese-style ERP views for the AdventureWorksLT sample.
-- The SalesLT source remains unchanged. The fixed FX rate is for demos only.

IF SCHEMA_ID(N'demo_jp') IS NULL
    EXEC(N'CREATE SCHEMA [demo_jp]');
GO

CREATE OR ALTER VIEW [demo_jp].[DimProductCategory] AS
SELECT
    c.[ProductCategoryID] AS [ProductCategoryKey],
    c.[ParentProductCategoryID] AS [ParentProductCategoryKey],
    CASE c.[Name]
        WHEN N'Bikes' THEN N'自転車'
        WHEN N'Mountain Bikes' THEN N'マウンテンバイク'
        WHEN N'Road Bikes' THEN N'ロードバイク'
        WHEN N'Touring Bikes' THEN N'ツーリングバイク'
        WHEN N'Components' THEN N'部品'
        WHEN N'Handlebars' THEN N'ハンドル'
        WHEN N'Bottom Brackets' THEN N'ボトムブラケット'
        WHEN N'Brakes' THEN N'ブレーキ'
        WHEN N'Chains' THEN N'チェーン'
        WHEN N'Cranksets' THEN N'クランク'
        WHEN N'Derailleurs' THEN N'変速機'
        WHEN N'Forks' THEN N'フォーク'
        WHEN N'Headsets' THEN N'ヘッドセット'
        WHEN N'Mountain Frames' THEN N'MTB フレーム'
        WHEN N'Pedals' THEN N'ペダル'
        WHEN N'Road Frames' THEN N'ロードフレーム'
        WHEN N'Saddles' THEN N'サドル'
        WHEN N'Touring Frames' THEN N'ツーリングフレーム'
        WHEN N'Wheels' THEN N'ホイール'
        WHEN N'Clothing' THEN N'ウェア'
        WHEN N'Bib-Shorts' THEN N'ビブショーツ'
        WHEN N'Caps' THEN N'キャップ'
        WHEN N'Gloves' THEN N'グローブ'
        WHEN N'Jerseys' THEN N'ジャージ'
        WHEN N'Shorts' THEN N'ショーツ'
        WHEN N'Socks' THEN N'ソックス'
        WHEN N'Tights' THEN N'タイツ'
        WHEN N'Vests' THEN N'ベスト'
        WHEN N'Accessories' THEN N'アクセサリー'
        WHEN N'Bike Racks' THEN N'キャリア'
        WHEN N'Bottles and Cages' THEN N'ボトル・ケージ'
        WHEN N'Cleaners' THEN N'クリーナー'
        WHEN N'Fenders' THEN N'フェンダー'
        WHEN N'Helmets' THEN N'ヘルメット'
        WHEN N'Hydration Packs' THEN N'ハイドレーションバッグ'
        WHEN N'Lights' THEN N'ライト'
        WHEN N'Locks' THEN N'鍵'
        WHEN N'Panniers' THEN N'パニアバッグ'
        WHEN N'Pumps' THEN N'空気入れ'
        WHEN N'Tires and Tubes' THEN N'タイヤ・チューブ'
        ELSE N'その他分類'
    END AS [CategoryNameJa],
    c.[Name] AS [CategoryNameOriginal]
FROM [SalesLT].[ProductCategory] AS c;
GO

CREATE OR ALTER VIEW [demo_jp].[DimProduct] AS
SELECT
    p.[ProductID] AS [ProductKey],
    p.[ProductNumber],
    CONCAT(c.[CategoryNameJa], N' ', p.[ProductNumber]) AS [ProductNameJa],
    p.[Name] AS [ProductNameOriginal],
    p.[ProductCategoryID] AS [ProductCategoryKey],
    c.[CategoryNameJa],
    CASE
        WHEN p.[Color] IS NULL THEN N'不明'
        WHEN p.[Color] = N'Black' THEN N'黒'
        WHEN p.[Color] = N'Blue' THEN N'青'
        WHEN p.[Color] = N'Grey' THEN N'グレー'
        WHEN p.[Color] = N'Multi' THEN N'マルチ'
        WHEN p.[Color] = N'Red' THEN N'赤'
        WHEN p.[Color] = N'Silver' THEN N'シルバー'
        WHEN p.[Color] = N'White' THEN N'白'
        WHEN p.[Color] = N'Yellow' THEN N'黄'
        ELSE N'その他色'
    END AS [ColorNameJa],
    COALESCE(p.[Color], N'Unknown') AS [ColorNameOriginal],
    COALESCE(p.[Size], N'') AS [SizeOriginal],
    CONVERT(decimal(19, 4), p.[StandardCost]) AS [StandardCostOriginal],
    CONVERT(decimal(19, 4), p.[ListPrice]) AS [ListPriceOriginal],
    CONVERT(decimal(19, 4), p.[StandardCost] * 150.0) AS [StandardCostJPY],
    CONVERT(decimal(19, 4), p.[ListPrice] * 150.0) AS [ListPriceJPY]
FROM [SalesLT].[Product] AS p
JOIN [demo_jp].[DimProductCategory] AS c
    ON c.[ProductCategoryKey] = p.[ProductCategoryID];
GO

CREATE OR ALTER VIEW [demo_jp].[DimAddress] AS
SELECT
    a.[AddressID] AS [AddressKey],
    CONCAT(
        CHOOSE((((a.[AddressID] + 1) % 8) + 8) % 8 + 1,
            N'東京都', N'大阪府', N'神奈川県', N'愛知県',
            N'福岡県', N'北海道', N'宮城県', N'京都府'),
        CHOOSE((((a.[AddressID] + 1) % 8) + 8) % 8 + 1,
            N'中央区', N'北区', N'西区', N'港区',
            N'博多区', N'青葉区', N'千種区', N'伏見区'),
        N'示範町 ',
        ((a.[AddressID] * 7 + 3) % 90) + 1,
        N'-',
        ((a.[AddressID] * 3 + 7) % 20) + 1
    ) AS [AddressLine1Ja],
    CHOOSE((((a.[AddressID] + 1) % 8) + 8) % 8 + 1,
        N'中央区', N'北区', N'西区', N'港区',
        N'博多区', N'青葉区', N'千種区', N'伏見区') AS [CityJa],
    CHOOSE((((a.[AddressID] + 1) % 8) + 8) % 8 + 1,
        N'東京都', N'大阪府', N'神奈川県', N'愛知県',
        N'福岡県', N'北海道', N'宮城県', N'京都府') AS [RegionJa],
    N'日本' AS [CountryRegionJa],
    CONCAT(
        RIGHT(N'000' + CONVERT(nvarchar(3), ((a.[AddressID] + 99) % 900) + 100), 3),
        N'-',
        RIGHT(N'0000' + CONVERT(nvarchar(4), a.[AddressID] % 10000), 4)
    ) AS [PostalCodeDemo],
    CONCAT_WS(N', ', a.[AddressLine1], a.[City], a.[StateProvince], a.[CountryRegion]) AS [AddressOriginal]
FROM [SalesLT].[Address] AS a;
GO

CREATE OR ALTER VIEW [demo_jp].[DimCustomer] AS
WITH [SalesPeople] AS
(
    SELECT
        c.[SalesPerson],
        ROW_NUMBER() OVER (ORDER BY c.[SalesPerson]) AS [SalesPersonSequence]
    FROM [SalesLT].[Customer] AS c
    GROUP BY c.[SalesPerson]
)
SELECT
    c.[CustomerID] AS [CustomerKey],
    CONCAT(
        CHOOSE(((c.[CustomerID] + 9) % 12) + 1,
            N'佐藤', N'鈴木', N'高橋', N'田中', N'伊藤', N'渡辺',
            N'山本', N'中村', N'小林', N'加藤', N'吉田', N'山田'),
        N' ',
        CHOOSE(((c.[CustomerID] + 4) % 12) + 1,
            N'葵', N'陽太', N'美咲', N'蓮', N'結衣', N'大輔',
            N'さくら', N'健太', N'彩', N'悠真', N'凛', N'拓也')
    ) AS [CustomerNameJa],
    CONCAT_WS(N' ', c.[FirstName], c.[LastName]) AS [CustomerNameOriginal],
    CONCAT(
        CHOOSE(((c.[CustomerID] + 1) % 8) + 1,
            N'東都商会', N'青空精機', N'みずほテック', N'未来物流',
            N'中央サイクル', N'桜機工', N'北斗エンジニアリング', N'ひかり産業'),
        N'（デモ会社 ',
        c.[CustomerID],
        N'）'
    ) AS [CompanyNameJa],
    c.[CompanyName] AS [CompanyNameOriginal],
    CHOOSE(((COALESCE(sp.[SalesPersonSequence], 1) - 1 + 9) % 12) + 1,
        N'佐藤', N'鈴木', N'高橋', N'田中', N'伊藤', N'渡辺',
        N'山本', N'中村', N'小林', N'加藤', N'吉田', N'山田') AS [SalesPersonNameJa],
    COALESCE(c.[SalesPerson], N'Unknown') AS [SalesPersonOriginal],
    CONCAT(N'customer-', c.[CustomerID], N'@example.com') AS [EmailAddressDemo],
    CONCAT(N'03-0000-', RIGHT(N'0000' + CONVERT(nvarchar(4), c.[CustomerID] % 10000), 4)) AS [PhoneNumberDemo]
FROM [SalesLT].[Customer] AS c
LEFT JOIN [SalesPeople] AS sp
    ON ISNULL(sp.[SalesPerson], N'') = ISNULL(c.[SalesPerson], N'');
GO

CREATE OR ALTER VIEW [demo_jp].[FactSalesOrder] AS
SELECT
    h.[SalesOrderID] AS [SalesOrderKey],
    h.[SalesOrderNumber],
    h.[CustomerID] AS [CustomerKey],
    h.[ShipToAddressID] AS [ShipToAddressKey],
    h.[BillToAddressID] AS [BillToAddressKey],
    CAST(h.[OrderDate] AS date) AS [OrderDate],
    CAST(h.[DueDate] AS date) AS [DueDate],
    CAST(h.[ShipDate] AS date) AS [ShipDate],
    CASE h.[Status]
        WHEN 1 THEN N'処理中'
        WHEN 2 THEN N'承認済み'
        WHEN 3 THEN N'滞留'
        WHEN 4 THEN N'却下'
        WHEN 5 THEN N'出荷済み'
        WHEN 6 THEN N'取消'
        ELSE N'不明'
    END AS [OrderStatusJa],
    h.[Status] AS [OrderStatusOriginal],
    CASE h.[OnlineOrderFlag] WHEN 1 THEN N'オンライン' ELSE N'営業担当' END AS [SalesChannelJa],
    h.[ShipMethod] AS [ShipMethodOriginal],
    CONVERT(decimal(19, 4), h.[SubTotal]) AS [SubTotalOriginal],
    CONVERT(decimal(19, 4), h.[TaxAmt]) AS [TaxAmountOriginal],
    CONVERT(decimal(19, 4), h.[Freight]) AS [FreightOriginal],
    CONVERT(decimal(19, 4), h.[TotalDue]) AS [TotalDueOriginal],
    CONVERT(decimal(19, 4), h.[SubTotal] * 150.0) AS [SubTotalJPY],
    CONVERT(decimal(19, 4), h.[TaxAmt] * 150.0) AS [TaxAmountJPY],
    CONVERT(decimal(19, 4), h.[Freight] * 150.0) AS [FreightJPY],
    CONVERT(decimal(19, 4), h.[TotalDue] * 150.0) AS [TotalDueJPY]
FROM [SalesLT].[SalesOrderHeader] AS h;
GO

CREATE OR ALTER VIEW [demo_jp].[FactSalesOrderLine] AS
SELECT
    CONCAT(CONVERT(nvarchar(20), d.[SalesOrderID]), N'-', CONVERT(nvarchar(20), d.[SalesOrderDetailID]))
        AS [SalesOrderLineKey],
    d.[SalesOrderID] AS [SalesOrderKey],
    d.[SalesOrderDetailID] AS [SalesOrderDetailKey],
    d.[ProductID] AS [ProductKey],
    d.[OrderQty] AS [OrderQuantity],
    CONVERT(decimal(19, 4), d.[UnitPrice]) AS [UnitPriceOriginal],
    CONVERT(decimal(9, 4), d.[UnitPriceDiscount]) AS [UnitPriceDiscountOriginal],
    CONVERT(decimal(19, 6), d.[LineTotal]) AS [LineTotalOriginal],
    CONVERT(decimal(19, 4), d.[UnitPrice] * 150.0) AS [UnitPriceJPY],
    CONVERT(decimal(19, 6), d.[LineTotal] * 150.0) AS [LineTotalJPY]
FROM [SalesLT].[SalesOrderDetail] AS d;
GO

CREATE OR ALTER VIEW [demo_jp].[Reconciliation] AS
WITH [Source] AS
(
    SELECT
        COUNT_BIG(*) AS [OrderCount],
        COALESCE(SUM(CONVERT(decimal(19, 4), h.[SubTotal])), 0) AS [SubTotal],
        COALESCE(SUM(CONVERT(decimal(19, 4), h.[TotalDue])), 0) AS [TotalDue],
        COALESCE(SUM(CONVERT(decimal(19, 4), h.[TotalDue]) * 150.0), 0) AS [ExpectedTotalDueJPY]
    FROM [SalesLT].[SalesOrderHeader] AS h
),
[SourceLines] AS
(
    SELECT
        COALESCE(SUM(CONVERT(decimal(19, 6), d.[LineTotal])), 0) AS [LineTotal]
    FROM [SalesLT].[SalesOrderDetail] AS d
),
[Demo] AS
(
    SELECT
        COUNT_BIG(*) AS [OrderCount],
        COALESCE(SUM(f.[SubTotalOriginal]), 0) AS [SubTotal],
        COALESCE(SUM(f.[TotalDueOriginal]), 0) AS [TotalDue],
        COALESCE(SUM(f.[TotalDueJPY]), 0) AS [TotalDueJPY]
    FROM [demo_jp].[FactSalesOrder] AS f
)
SELECT
    s.[OrderCount] AS [SourceOrderCount],
    d.[OrderCount] AS [DemoOrderCount],
    s.[OrderCount] - d.[OrderCount] AS [OrderCountDifference],
    s.[SubTotal] AS [SourceSubTotal],
    sl.[LineTotal] AS [SourceLineTotal],
    s.[SubTotal] - sl.[LineTotal] AS [SourceSubTotalToLineDifference],
    d.[SubTotal] AS [DemoSubTotal],
    s.[SubTotal] - d.[SubTotal] AS [SubTotalDifference],
    s.[TotalDue] AS [SourceTotalDue],
    d.[TotalDue] AS [DemoTotalDue],
    s.[TotalDue] - d.[TotalDue] AS [TotalDueDifference],
    d.[TotalDueJPY] AS [DemoTotalDueJPY],
    s.[ExpectedTotalDueJPY] AS [ExpectedTotalDueJPY],
    d.[TotalDueJPY] - s.[ExpectedTotalDueJPY] AS [TotalDueJPYDifference],
    CONVERT(decimal(9, 4), 150.0) AS [DemoFXRate]
FROM [Source] AS s
CROSS JOIN [SourceLines] AS sl
CROSS JOIN [Demo] AS d;
GO
