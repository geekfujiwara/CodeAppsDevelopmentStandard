-- Materialize the read-only demo views as ERP Gold tables for semantic model and Ontology bindings.
IF SCHEMA_ID(N'erp_gold') IS NULL
    EXEC(N'CREATE SCHEMA [erp_gold]');
GO

IF OBJECT_ID(N'erp_gold.DimProductCategory', N'U') IS NULL
    SELECT * INTO [erp_gold].[DimProductCategory] FROM [demo_jp].[DimProductCategory];
ELSE
BEGIN
    TRUNCATE TABLE [erp_gold].[DimProductCategory];
    INSERT INTO [erp_gold].[DimProductCategory] SELECT * FROM [demo_jp].[DimProductCategory];
END;
GO

IF OBJECT_ID(N'erp_gold.DimProduct', N'U') IS NULL
    SELECT * INTO [erp_gold].[DimProduct] FROM [demo_jp].[DimProduct];
ELSE
BEGIN
    TRUNCATE TABLE [erp_gold].[DimProduct];
    ALTER TABLE [erp_gold].[DimProduct] ALTER COLUMN [StandardCostOriginal] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[DimProduct] ALTER COLUMN [ListPriceOriginal] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[DimProduct] ALTER COLUMN [StandardCostJPY] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[DimProduct] ALTER COLUMN [ListPriceJPY] decimal(19, 4) NULL;
    INSERT INTO [erp_gold].[DimProduct] SELECT * FROM [demo_jp].[DimProduct];
END;
GO

IF OBJECT_ID(N'erp_gold.DimAddress', N'U') IS NULL
    SELECT * INTO [erp_gold].[DimAddress] FROM [demo_jp].[DimAddress];
ELSE
BEGIN
    TRUNCATE TABLE [erp_gold].[DimAddress];
    INSERT INTO [erp_gold].[DimAddress] SELECT * FROM [demo_jp].[DimAddress];
END;
GO

IF OBJECT_ID(N'erp_gold.DimCustomer', N'U') IS NULL
    SELECT * INTO [erp_gold].[DimCustomer] FROM [demo_jp].[DimCustomer];
ELSE
BEGIN
    TRUNCATE TABLE [erp_gold].[DimCustomer];
    INSERT INTO [erp_gold].[DimCustomer] SELECT * FROM [demo_jp].[DimCustomer];
END;
GO

IF OBJECT_ID(N'erp_gold.FactSalesOrder', N'U') IS NULL
    SELECT * INTO [erp_gold].[FactSalesOrder] FROM [demo_jp].[FactSalesOrder];
ELSE
BEGIN
    TRUNCATE TABLE [erp_gold].[FactSalesOrder];
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [SubTotalOriginal] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [TaxAmountOriginal] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [FreightOriginal] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [TotalDueOriginal] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [SubTotalJPY] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [TaxAmountJPY] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [FreightJPY] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrder] ALTER COLUMN [TotalDueJPY] decimal(19, 4) NULL;
    INSERT INTO [erp_gold].[FactSalesOrder] SELECT * FROM [demo_jp].[FactSalesOrder];
END;
GO

IF OBJECT_ID(N'erp_gold.FactSalesOrderLine', N'U') IS NULL
    SELECT * INTO [erp_gold].[FactSalesOrderLine] FROM [demo_jp].[FactSalesOrderLine];
ELSE
BEGIN
    TRUNCATE TABLE [erp_gold].[FactSalesOrderLine];
    ALTER TABLE [erp_gold].[FactSalesOrderLine] ALTER COLUMN [UnitPriceOriginal] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrderLine] ALTER COLUMN [UnitPriceDiscountOriginal] decimal(9, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrderLine] ALTER COLUMN [LineTotalOriginal] decimal(19, 6) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrderLine] ALTER COLUMN [UnitPriceJPY] decimal(19, 4) NULL;
    ALTER TABLE [erp_gold].[FactSalesOrderLine] ALTER COLUMN [LineTotalJPY] decimal(19, 6) NULL;
    INSERT INTO [erp_gold].[FactSalesOrderLine] SELECT * FROM [demo_jp].[FactSalesOrderLine];
END;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_DimProduct_ProductCategoryKey' AND object_id = OBJECT_ID(N'erp_gold.DimProduct'))
    CREATE INDEX [IX_DimProduct_ProductCategoryKey] ON [erp_gold].[DimProduct]([ProductCategoryKey]);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_FactSalesOrder_CustomerKey' AND object_id = OBJECT_ID(N'erp_gold.FactSalesOrder'))
    CREATE INDEX [IX_FactSalesOrder_CustomerKey] ON [erp_gold].[FactSalesOrder]([CustomerKey]);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_FactSalesOrderLine_Order' AND object_id = OBJECT_ID(N'erp_gold.FactSalesOrderLine'))
    CREATE INDEX [IX_FactSalesOrderLine_Order] ON [erp_gold].[FactSalesOrderLine]([SalesOrderKey]);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_FactSalesOrderLine_Product' AND object_id = OBJECT_ID(N'erp_gold.FactSalesOrderLine'))
    CREATE INDEX [IX_FactSalesOrderLine_Product] ON [erp_gold].[FactSalesOrderLine]([ProductKey]);
GO

CREATE OR ALTER VIEW [erp_gold].[Reconciliation] AS
SELECT
    (SELECT COUNT_BIG(*) FROM [erp_gold].[DimCustomer]) AS [CustomerCount],
    (SELECT COUNT_BIG(*) FROM [erp_gold].[DimProduct]) AS [ProductCount],
    (SELECT COUNT_BIG(*) FROM [erp_gold].[FactSalesOrder]) AS [OrderCount],
    (SELECT COUNT_BIG(*) FROM [erp_gold].[FactSalesOrderLine]) AS [LineCount],
    (SELECT SUM(CONVERT(decimal(19, 4), [TotalDueOriginal])) FROM [erp_gold].[FactSalesOrder])
        AS [TotalDueOriginal],
    (SELECT SUM(CONVERT(decimal(19, 4), [TotalDueJPY])) FROM [erp_gold].[FactSalesOrder])
        AS [TotalDueJPY],
    (SELECT COUNT_BIG(*) FROM [erp_gold].[FactSalesOrder])
        - (SELECT COUNT_BIG(*) FROM [SalesLT].[SalesOrderHeader])
        AS [OrderCountDifference],
    (SELECT COUNT_BIG(*) FROM [erp_gold].[FactSalesOrderLine])
        - (SELECT COUNT_BIG(*) FROM [SalesLT].[SalesOrderDetail])
        AS [LineCountDifference],
    (SELECT SUM(CONVERT(decimal(19, 4), [TotalDueOriginal])) FROM [erp_gold].[FactSalesOrder])
        - (SELECT SUM(CONVERT(decimal(19, 4), [TotalDue])) FROM [SalesLT].[SalesOrderHeader])
        AS [TotalDueOriginalDifference],
    (SELECT SUM(CONVERT(decimal(19, 4), [TotalDueJPY])) FROM [erp_gold].[FactSalesOrder])
        - (SELECT SUM(CONVERT(decimal(19, 4), [TotalDue]) * 150.0) FROM [SalesLT].[SalesOrderHeader])
        AS [TotalDueJPYDifference],
    (SELECT SUM(CONVERT(decimal(19, 4), [SubTotalOriginal])) FROM [erp_gold].[FactSalesOrder])
        AS [OrderSubTotalOriginal],
    (SELECT SUM(CONVERT(decimal(19, 6), [LineTotalOriginal])) FROM [erp_gold].[FactSalesOrderLine])
        AS [SalesLineTotalOriginal],
    (SELECT SUM(CONVERT(decimal(19, 4), [SubTotalOriginal])) FROM [erp_gold].[FactSalesOrder])
        - (SELECT SUM(CONVERT(decimal(19, 6), [LineTotalOriginal])) FROM [erp_gold].[FactSalesOrderLine])
        AS [SubTotalToLineDifference];
GO
