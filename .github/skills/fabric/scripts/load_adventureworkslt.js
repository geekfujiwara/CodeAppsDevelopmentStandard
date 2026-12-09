"use strict";

import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { TextDecoder } from "node:util";

const require = createRequire(import.meta.url);
const __dirname = path.dirname(fileURLToPath(import.meta.url));

let sql;
try {
  sql = require("mssql");
} catch (error) {
  throw new Error(
    "mssql is not installed. Install it in a local, Git-ignored directory and set NODE_PATH, for example: npm install --prefix .local/fabric-sql-client mssql",
    { cause: error },
  );
}

function parseArgs(argv) {
  const options = {};
  for (let index = 0; index < argv.length; index += 1) {
    const argument = argv[index];
    if (argument === "--apply-demo-jp") {
      options.applyDemoJp = true;
      continue;
    }
    if (argument === "--demo-only") {
      options.demoOnly = true;
      options.applyDemoJp = true;
      continue;
    }
    if (argument === "--apply-demo-gold") {
      options.applyDemoGold = true;
      options.applyDemoJp = true;
      continue;
    }
    if (argument === "--repair-source-text") {
      options.repairSourceText = true;
      continue;
    }
    if (!argument.startsWith("--") || index + 1 >= argv.length) {
      throw new Error(`unexpected argument: ${argument}`);
    }
    options[argument.slice(2)] = argv[index + 1];
    index += 1;
  }
  return options;
}

function required(value, label) {
  if (!value) {
    throw new Error(`${label} is required`);
  }
  return value;
}

function nullable(value) {
  return value === "" ? null : value;
}

function integer(value, label) {
  const text = String(value ?? "").trim();
  if (!/^[+-]?\d+$/.test(text)) {
    throw new Error(`${label} is not a valid integer: ${JSON.stringify(value)}`);
  }
  const parsed = Number(text);
  if (!Number.isSafeInteger(parsed)) {
    throw new Error(`${label} is not a safe integer: ${JSON.stringify(value)}`);
  }
  return parsed;
}

function number(value, label) {
  const text = String(value ?? "").trim();
  if (!/^[+-]?\d+(?:\.\d+)?$/.test(text)) {
    throw new Error(`${label} is not a finite decimal number: ${JSON.stringify(value)}`);
  }
  const parsed = Number(text);
  if (!Number.isFinite(parsed)) {
    throw new Error(`${label} is not a finite number: ${JSON.stringify(value)}`);
  }
  return parsed;
}

function decimalScaled(value, label, places) {
  const text = String(value ?? "").trim();
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(text);
  if (!match) {
    throw new Error(`${label} is not a finite decimal number: ${JSON.stringify(value)}`);
  }
  const fraction = match[3] || "";
  if (fraction.length > places && /[1-9]/.test(fraction.slice(places))) {
    throw new Error(`${label} has more than ${places} decimal places: ${JSON.stringify(value)}`);
  }
  const scale = 10n ** BigInt(places);
  const scaled = BigInt(match[2]) * scale + BigInt((fraction + "0".repeat(places)).slice(0, places));
  return match[1] === "-" ? -scaled : scaled;
}

function formatScaled(value, places) {
  const negative = value < 0n;
  const absolute = negative ? -value : value;
  const scale = 10n ** BigInt(places);
  const whole = absolute / scale;
  const fraction = String(absolute % scale).padStart(places, "0");
  return `${negative ? "-" : ""}${whole}${places ? `.${fraction}` : ""}`;
}

function date(value, label) {
  if (!value) return null;
  const parsed = new Date(value.replace(" ", "T") + "Z");
  if (Number.isNaN(parsed.getTime())) {
    throw new Error(`${label} is not a valid date: ${JSON.stringify(value)}`);
  }
  return parsed;
}

function readRows(sourceDir, fileName, width) {
  const filePath = path.join(sourceDir, fileName);
  if (!fs.existsSync(filePath)) {
    throw new Error(`missing source file: ${filePath}`);
  }
  const bytes = fs.readFileSync(filePath);
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    text = new TextDecoder("windows-1252").decode(bytes);
  }
  const lines = text
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .filter((line) => line.length > 0);
  return lines.map((line, index) => {
    const values = line.split("\t");
    if (values.length !== width) {
      throw new Error(`${fileName} line ${index + 1} has ${values.length} columns; expected ${width}`);
    }
    return values;
  });
}

function tableDefinition(name, ddl, columns, rows) {
  return { name, ddl, columns, rows };
}

function prepareTables(sourceDir) {
  const address = readRows(sourceDir, "Address.csv", 9).map((row) => [
    integer(row[0], "AddressID"),
    row[1],
    nullable(row[2]),
    row[3],
    row[4],
    row[5],
    row[6],
    row[7],
    date(row[8], "Address.ModifiedDate"),
  ]);
  const customer = readRows(sourceDir, "Customer.csv", 15).map((row) => [
    integer(row[0], "CustomerID"),
    row[1] === "1",
    nullable(row[2]),
    row[3],
    nullable(row[4]),
    row[5],
    nullable(row[6]),
    nullable(row[7]),
    nullable(row[8]),
    nullable(row[9]),
    nullable(row[10]),
    row[13],
    date(row[14], "Customer.ModifiedDate"),
  ]);
  const category = readRows(sourceDir, "ProductCategory.csv", 5).map((row) => [
    integer(row[0], "ProductCategoryID"),
    nullable(row[1]) === null ? null : integer(row[1], "ParentProductCategoryID"),
    row[2],
    row[3],
    date(row[4], "ProductCategory.ModifiedDate"),
  ]);
  const product = readRows(sourceDir, "Product.csv", 17).map((row) => [
    integer(row[0], "ProductID"),
    row[1],
    row[2],
    nullable(row[3]),
    number(row[4], "Product.StandardCost"),
    number(row[5], "Product.ListPrice"),
    nullable(row[6]),
    nullable(row[7]) === null ? null : number(row[7], "Product.Weight"),
    nullable(row[8]) === null ? null : integer(row[8], "ProductCategoryID"),
    nullable(row[9]) === null ? null : integer(row[9], "ProductModelID"),
    date(row[10], "Product.SellStartDate"),
    date(row[11], "Product.SellEndDate"),
    date(row[12], "Product.DiscontinuedDate"),
    nullable(row[14]),
    row[15],
    date(row[16], "Product.ModifiedDate"),
  ]);
  const order = readRows(sourceDir, "SalesOrderHeader.csv", 22).map((row) => [
    integer(row[0], "SalesOrderID"),
    integer(row[1], "SalesOrderHeader.RevisionNumber"),
    date(row[2], "SalesOrderHeader.OrderDate"),
    date(row[3], "SalesOrderHeader.DueDate"),
    date(row[4], "SalesOrderHeader.ShipDate"),
    integer(row[5], "SalesOrderHeader.Status"),
    row[6] === "1",
    row[7],
    nullable(row[8]),
    nullable(row[9]),
    integer(row[10], "SalesOrderHeader.CustomerID"),
    nullable(row[11]) === null ? null : integer(row[11], "ShipToAddressID"),
    nullable(row[12]) === null ? null : integer(row[12], "BillToAddressID"),
    row[13],
    nullable(row[14]),
    number(row[15], "SalesOrderHeader.SubTotal"),
    number(row[16], "SalesOrderHeader.TaxAmt"),
    number(row[17], "SalesOrderHeader.Freight"),
    number(row[18], "SalesOrderHeader.TotalDue"),
    nullable(row[19]),
    row[20],
    date(row[21], "SalesOrderHeader.ModifiedDate"),
  ]);
  const line = readRows(sourceDir, "SalesOrderDetail.csv", 9).map((row) => [
    integer(row[0], "SalesOrderDetail.SalesOrderID"),
    integer(row[1], "SalesOrderDetailID"),
    integer(row[2], "SalesOrderDetail.OrderQty"),
    integer(row[3], "SalesOrderDetail.ProductID"),
    number(row[4], "SalesOrderDetail.UnitPrice"),
    number(row[5], "SalesOrderDetail.UnitPriceDiscount"),
    number(row[6], "SalesOrderDetail.LineTotal"),
    row[7],
    date(row[8], "SalesOrderDetail.ModifiedDate"),
  ]);

  const tables = [
    tableDefinition(
      "Address",
      `CREATE TABLE [SalesLT].[Address] (
        [AddressID] int NOT NULL CONSTRAINT [PK_Address] PRIMARY KEY,
        [AddressLine1] nvarchar(60) NOT NULL,
        [AddressLine2] nvarchar(60) NULL,
        [City] nvarchar(30) NOT NULL,
        [StateProvince] nvarchar(50) NOT NULL,
        [CountryRegion] nvarchar(50) NOT NULL,
        [PostalCode] nvarchar(15) NOT NULL,
        [rowguid] uniqueidentifier NOT NULL,
        [ModifiedDate] datetime2 NOT NULL
      );`,
      [
        ["AddressID", sql.Int], ["AddressLine1", sql.NVarChar(60)], ["AddressLine2", sql.NVarChar(60)],
        ["City", sql.NVarChar(30)], ["StateProvince", sql.NVarChar(50)], ["CountryRegion", sql.NVarChar(50)],
        ["PostalCode", sql.NVarChar(15)], ["rowguid", sql.UniqueIdentifier], ["ModifiedDate", sql.DateTime2],
      ],
      address,
    ),
    tableDefinition(
      "Customer",
      `CREATE TABLE [SalesLT].[Customer] (
        [CustomerID] int NOT NULL CONSTRAINT [PK_Customer] PRIMARY KEY,
        [NameStyle] bit NOT NULL,
        [Title] nvarchar(8) NULL,
        [FirstName] nvarchar(50) NOT NULL,
        [MiddleName] nvarchar(50) NULL,
        [LastName] nvarchar(50) NOT NULL,
        [Suffix] nvarchar(10) NULL,
        [CompanyName] nvarchar(128) NULL,
        [SalesPerson] nvarchar(256) NULL,
        [EmailAddress] nvarchar(50) NULL,
        [Phone] nvarchar(25) NULL,
        [rowguid] uniqueidentifier NOT NULL,
        [ModifiedDate] datetime2 NOT NULL
      );`,
      [
        ["CustomerID", sql.Int], ["NameStyle", sql.Bit], ["Title", sql.NVarChar(8)],
        ["FirstName", sql.NVarChar(50)], ["MiddleName", sql.NVarChar(50)], ["LastName", sql.NVarChar(50)],
        ["Suffix", sql.NVarChar(10)], ["CompanyName", sql.NVarChar(128)], ["SalesPerson", sql.NVarChar(256)],
        ["EmailAddress", sql.NVarChar(50)], ["Phone", sql.NVarChar(25)], ["rowguid", sql.UniqueIdentifier],
        ["ModifiedDate", sql.DateTime2],
      ],
      customer,
    ),
    tableDefinition(
      "ProductCategory",
      `CREATE TABLE [SalesLT].[ProductCategory] (
        [ProductCategoryID] int NOT NULL CONSTRAINT [PK_ProductCategory] PRIMARY KEY,
        [ParentProductCategoryID] int NULL,
        [Name] nvarchar(50) NOT NULL,
        [rowguid] uniqueidentifier NOT NULL,
        [ModifiedDate] datetime2 NOT NULL
      );`,
      [
        ["ProductCategoryID", sql.Int], ["ParentProductCategoryID", sql.Int],
        ["Name", sql.NVarChar(50)], ["rowguid", sql.UniqueIdentifier], ["ModifiedDate", sql.DateTime2],
      ],
      category,
    ),
    tableDefinition(
      "Product",
      `CREATE TABLE [SalesLT].[Product] (
        [ProductID] int NOT NULL CONSTRAINT [PK_Product] PRIMARY KEY,
        [Name] nvarchar(50) NOT NULL,
        [ProductNumber] nvarchar(25) NOT NULL,
        [Color] nvarchar(15) NULL,
        [StandardCost] money NOT NULL,
        [ListPrice] money NOT NULL,
        [Size] nvarchar(5) NULL,
        [Weight] decimal(8,2) NULL,
        [ProductCategoryID] int NULL,
        [ProductModelID] int NULL,
        [SellStartDate] datetime2 NOT NULL,
        [SellEndDate] datetime2 NULL,
        [DiscontinuedDate] datetime2 NULL,
        [ThumbnailPhotoFileName] nvarchar(50) NULL,
        [rowguid] uniqueidentifier NOT NULL,
        [ModifiedDate] datetime2 NOT NULL
      );`,
      [
        ["ProductID", sql.Int], ["Name", sql.NVarChar(50)], ["ProductNumber", sql.NVarChar(25)],
        ["Color", sql.NVarChar(15)], ["StandardCost", sql.Money], ["ListPrice", sql.Money],
        ["Size", sql.NVarChar(5)], ["Weight", sql.Decimal(8, 2)], ["ProductCategoryID", sql.Int],
        ["ProductModelID", sql.Int], ["SellStartDate", sql.DateTime2], ["SellEndDate", sql.DateTime2],
        ["DiscontinuedDate", sql.DateTime2], ["ThumbnailPhotoFileName", sql.NVarChar(50)],
        ["rowguid", sql.UniqueIdentifier], ["ModifiedDate", sql.DateTime2],
      ],
      product,
    ),
    tableDefinition(
      "SalesOrderHeader",
      `CREATE TABLE [SalesLT].[SalesOrderHeader] (
        [SalesOrderID] int NOT NULL CONSTRAINT [PK_SalesOrderHeader] PRIMARY KEY,
        [RevisionNumber] tinyint NOT NULL,
        [OrderDate] datetime2 NOT NULL,
        [DueDate] datetime2 NOT NULL,
        [ShipDate] datetime2 NULL,
        [Status] tinyint NOT NULL,
        [OnlineOrderFlag] bit NOT NULL,
        [SalesOrderNumber] nvarchar(25) NOT NULL,
        [PurchaseOrderNumber] nvarchar(25) NULL,
        [AccountNumber] nvarchar(15) NULL,
        [CustomerID] int NOT NULL,
        [ShipToAddressID] int NULL,
        [BillToAddressID] int NULL,
        [ShipMethod] nvarchar(50) NOT NULL,
        [CreditCardApprovalCode] varchar(15) NULL,
        [SubTotal] money NOT NULL,
        [TaxAmt] money NOT NULL,
        [Freight] money NOT NULL,
        [TotalDue] money NOT NULL,
        [Comment] nvarchar(max) NULL,
        [rowguid] uniqueidentifier NOT NULL,
        [ModifiedDate] datetime2 NOT NULL
      );`,
      [
        ["SalesOrderID", sql.Int], ["RevisionNumber", sql.TinyInt], ["OrderDate", sql.DateTime2],
        ["DueDate", sql.DateTime2], ["ShipDate", sql.DateTime2], ["Status", sql.TinyInt],
        ["OnlineOrderFlag", sql.Bit], ["SalesOrderNumber", sql.NVarChar(25)],
        ["PurchaseOrderNumber", sql.NVarChar(25)], ["AccountNumber", sql.NVarChar(15)],
        ["CustomerID", sql.Int], ["ShipToAddressID", sql.Int], ["BillToAddressID", sql.Int],
        ["ShipMethod", sql.NVarChar(50)], ["CreditCardApprovalCode", sql.VarChar(15)],
        ["SubTotal", sql.Money], ["TaxAmt", sql.Money], ["Freight", sql.Money], ["TotalDue", sql.Money],
        ["Comment", sql.NVarChar(sql.MAX)], ["rowguid", sql.UniqueIdentifier], ["ModifiedDate", sql.DateTime2],
      ],
      order,
    ),
    tableDefinition(
      "SalesOrderDetail",
      `CREATE TABLE [SalesLT].[SalesOrderDetail] (
        [SalesOrderID] int NOT NULL,
        [SalesOrderDetailID] int NOT NULL,
        [OrderQty] smallint NOT NULL,
        [ProductID] int NOT NULL,
        [UnitPrice] money NOT NULL,
        [UnitPriceDiscount] money NOT NULL,
        [LineTotal] decimal(19,6) NOT NULL,
        [rowguid] uniqueidentifier NOT NULL,
        [ModifiedDate] datetime2 NOT NULL,
        CONSTRAINT [PK_SalesOrderDetail] PRIMARY KEY ([SalesOrderID], [SalesOrderDetailID])
      );`,
      [
        ["SalesOrderID", sql.Int], ["SalesOrderDetailID", sql.Int], ["OrderQty", sql.SmallInt],
        ["ProductID", sql.Int], ["UnitPrice", sql.Money], ["UnitPriceDiscount", sql.Money],
        ["LineTotal", sql.Decimal(19, 6)], ["rowguid", sql.UniqueIdentifier], ["ModifiedDate", sql.DateTime2],
      ],
      line,
    ),
  ];

  const rowsById = (rows) => new Set(rows.map((row) => row[0]));
  const addressIds = rowsById(address);
  const customerIds = rowsById(customer);
  const categoryIds = rowsById(category);
  const productIds = rowsById(product);
  const orderIds = rowsById(order);

  for (const row of product) {
    if (row[8] !== null && !categoryIds.has(row[8])) throw new Error(`Product ${row[0]} has unknown category ${row[8]}`);
  }
  for (const row of order) {
    if (!customerIds.has(row[10])) throw new Error(`Sales order ${row[0]} has unknown customer ${row[10]}`);
    if (row[11] !== null && !addressIds.has(row[11])) throw new Error(`Sales order ${row[0]} has unknown ship address ${row[11]}`);
    if (row[12] !== null && !addressIds.has(row[12])) throw new Error(`Sales order ${row[0]} has unknown bill address ${row[12]}`);
  }
  for (const row of line) {
    if (!orderIds.has(row[0])) throw new Error(`Sales line ${row[0]}/${row[1]} has unknown order`);
    if (!productIds.has(row[3])) throw new Error(`Sales line ${row[0]}/${row[1]} has unknown product ${row[3]}`);
  }

  return tables;
}

function sourceExpectations(tables) {
  const byName = (name) => {
    const table = tables.find((candidate) => candidate.name === name);
    if (!table) throw new Error(`missing prepared source table ${name}`);
    return table;
  };
  const sumColumn = (tableName, columnName, places) => {
    const table = byName(tableName);
    const columnIndex = table.columns.findIndex(([name]) => name === columnName);
    if (columnIndex < 0) throw new Error(`${tableName} is missing ${columnName}`);
    return table.rows.reduce(
      (total, row) => total + decimalScaled(row[columnIndex], `${tableName}.${columnName}`, places),
      0n,
    );
  };
  const totalDue = sumColumn("SalesOrderHeader", "TotalDue", 4);
  return {
    customers: byName("Customer").rows.length,
    products: byName("Product").rows.length,
    orders: byName("SalesOrderHeader").rows.length,
    lines: byName("SalesOrderDetail").rows.length,
    totalDue,
    subTotal: sumColumn("SalesOrderHeader", "SubTotal", 4),
    totalDueJPY: totalDue * 150n,
    lineTotal: sumColumn("SalesOrderDetail", "LineTotal", 6),
  };
}

function assertScaled(record, field, expected, places, label = field) {
  const actual = decimalScaled(record[field], label, places);
  if (actual !== expected) {
    throw new Error(
      `${label} mismatch: expected ${formatScaled(expected, places)}, database=${String(record[field])}`,
    );
  }
}

function assertDemoReconciliation(reconciliation, expected) {
  if (!reconciliation) throw new Error("demo_jp reconciliation returned no rows");
  for (const field of [
    "OrderCountDifference",
    "SubTotalDifference",
    "TotalDueDifference",
    "TotalDueJPYDifference",
  ]) {
    assertScaled(reconciliation, field, 0n, 4);
  }
  if (integer(reconciliation.SourceOrderCount, "SourceOrderCount") !== expected.orders) {
    throw new Error(`SourceOrderCount mismatch: source=${expected.orders}, database=${reconciliation.SourceOrderCount}`);
  }
  if (integer(reconciliation.DemoOrderCount, "DemoOrderCount") !== expected.orders) {
    throw new Error(`DemoOrderCount mismatch: source=${expected.orders}, database=${reconciliation.DemoOrderCount}`);
  }
  assertScaled(reconciliation, "SourceTotalDue", expected.totalDue, 4);
  assertScaled(reconciliation, "DemoTotalDue", expected.totalDue, 4);
  assertScaled(reconciliation, "DemoTotalDueJPY", expected.totalDueJPY, 4);
  assertScaled(reconciliation, "ExpectedTotalDueJPY", expected.totalDueJPY, 4);
  assertScaled(reconciliation, "DemoFXRate", 150n * 10_000n, 4);
}

function assertGoldReconciliation(reconciliation, expected) {
  if (!reconciliation) throw new Error("erp_gold reconciliation returned no rows");
  const counts = {
    CustomerCount: expected.customers,
    ProductCount: expected.products,
    OrderCount: expected.orders,
    LineCount: expected.lines,
  };
  for (const [field, expectedCount] of Object.entries(counts)) {
    if (integer(reconciliation[field], field) !== expectedCount) {
      throw new Error(`${field} mismatch: source=${expectedCount}, database=${reconciliation[field]}`);
    }
  }
  assertScaled(reconciliation, "TotalDueOriginal", expected.totalDue, 4);
  assertScaled(reconciliation, "TotalDueJPY", expected.totalDueJPY, 4);
  for (const field of ["OrderCountDifference", "LineCountDifference", "TotalDueOriginalDifference", "TotalDueJPYDifference"]) {
    const places = field.includes("Count") ? 0 : 4;
    assertScaled(reconciliation, field, 0n, places);
  }
}

async function assertNewSalesSchema(transaction) {
  const result = await transaction.request().query(
    `SELECT COUNT(*) AS existingObjects
     FROM sys.objects
     WHERE schema_id = SCHEMA_ID(N'SalesLT')`,
  );
  if (result.recordset[0].existingObjects !== 0) {
    throw new Error("SalesLT already contains objects; refusing to replace or append source data");
  }
  await transaction.request().batch("IF SCHEMA_ID(N'SalesLT') IS NULL EXEC(N'CREATE SCHEMA [SalesLT] AUTHORIZATION [dbo]')");
}

async function readDatabaseSource(transaction) {
  const result = await transaction.request().query(`
    SELECT
      (SELECT COUNT_BIG(*) FROM [SalesLT].[Customer]) AS customers,
      (SELECT COUNT_BIG(*) FROM [SalesLT].[Product]) AS products,
      (SELECT COUNT_BIG(*) FROM [SalesLT].[SalesOrderHeader]) AS orders,
      (SELECT COUNT_BIG(*) FROM [SalesLT].[SalesOrderDetail]) AS lines,
      CONVERT(nvarchar(50), (
        SELECT SUM(CONVERT(decimal(19,4), [TotalDue])) FROM [SalesLT].[SalesOrderHeader]
      )) AS totalDue,
      CONVERT(nvarchar(50), (
        SELECT SUM(CONVERT(decimal(19,4), [SubTotal])) FROM [SalesLT].[SalesOrderHeader]
      )) AS subTotal,
      CONVERT(nvarchar(50), (
        SELECT SUM(CONVERT(decimal(19,6), [LineTotal])) FROM [SalesLT].[SalesOrderDetail]
      )) AS lineTotal
  `);
  const row = result.recordset[0];
  if (!row) throw new Error("SalesLT source verification returned no rows");
  return {
    record: row,
    values: {
      customers: integer(row.customers, "database customers"),
      products: integer(row.products, "database products"),
      orders: integer(row.orders, "database orders"),
      lines: integer(row.lines, "database lines"),
      totalDue: decimalScaled(row.totalDue, "database TotalDue", 4),
      subTotal: decimalScaled(row.subTotal, "database SubTotal", 4),
      totalDueJPY: decimalScaled(row.totalDue, "database TotalDueJPY", 4) * 150n,
      lineTotal: decimalScaled(row.lineTotal, "database LineTotal", 6),
    },
  };
}

async function verifyDatabaseSource(transaction, expected) {
  const actual = await readDatabaseSource(transaction);
  for (const field of ["customers", "products", "orders", "lines"]) {
    if (actual.values[field] !== expected[field]) {
      throw new Error(`${field} count mismatch: source=${expected[field]}, database=${actual.values[field]}`);
    }
  }
  for (const [field, places] of [["totalDue", 4], ["subTotal", 4], ["lineTotal", 6]]) {
    if (actual.values[field] !== expected[field]) {
      throw new Error(
        `${field} mismatch: source=${formatScaled(expected[field], places)}, database=${actual.record[field]}`,
      );
    }
  }
  return actual;
}

async function insertRows(transaction, table) {
  const chunkSize = Math.max(1, Math.min(100, Math.floor(2000 / table.columns.length)));
  for (let offset = 0; offset < table.rows.length; offset += chunkSize) {
    const rows = table.rows.slice(offset, offset + chunkSize);
    const request = transaction.request();
    const placeholders = rows.map((row, rowIndex) => {
      const values = row.map((value, columnIndex) => {
        const parameter = `p${offset}_${rowIndex}_${columnIndex}`;
        request.input(parameter, table.columns[columnIndex][1], value);
        return `@${parameter}`;
      });
      return `(${values.join(", ")})`;
    });
    const columnNames = table.columns.map(([name]) => `[${name}]`).join(", ");
    await request.query(
      `INSERT INTO [SalesLT].[${table.name}] (${columnNames}) VALUES ${placeholders.join(", ")}`,
    );
  }
}

async function applySqlFile(transaction, sqlPath) {
  const content = fs.readFileSync(sqlPath, "utf8");
  const batches = content.split(/^\s*GO\s*$/gim).filter((batch) => batch.trim());
  for (const batch of batches) {
    await transaction.request().batch(batch);
  }
}

async function withTransaction(pool, action) {
  const transaction = new sql.Transaction(pool);
  await transaction.begin();
  try {
    const result = await action(transaction);
    await transaction.commit();
    return result;
  } catch (error) {
    try {
      await transaction.rollback();
    } catch (rollbackError) {
      throw new AggregateError([error, rollbackError], "SQL work failed and rollback also failed");
    }
    throw error;
  }
}

async function repairSourceText(transaction, tables) {
  const repairColumns = {
    Address: ["AddressLine1", "AddressLine2", "City", "StateProvince", "CountryRegion", "PostalCode"],
    Customer: ["Title", "FirstName", "MiddleName", "LastName", "Suffix", "CompanyName", "SalesPerson", "EmailAddress", "Phone"],
    ProductCategory: ["Name"],
    Product: ["Name", "ProductNumber", "Color", "Size", "ThumbnailPhotoFileName"],
    SalesOrderHeader: ["SalesOrderNumber", "PurchaseOrderNumber", "AccountNumber", "ShipMethod", "CreditCardApprovalCode", "Comment"],
  };
  for (const table of tables) {
    const names = repairColumns[table.name] || [];
    const textColumns = names.map((name) => {
      const index = table.columns.findIndex(([candidate]) => candidate === name);
      if (index < 0) throw new Error(`${table.name} is missing repair column ${name}`);
      return { name, type: table.columns[index][1], index };
    });
    if (textColumns.length === 0) continue;
    const keyColumns = table.name === "SalesOrderHeader"
      ? ["SalesOrderID"]
      : table.name === "SalesOrderDetail"
        ? ["SalesOrderID", "SalesOrderDetailID"]
        : [`${table.name}ID`];
    for (const row of table.rows) {
      const request = transaction.request();
      const assignments = textColumns.map(({ name, type, index }) => {
        const parameter = `value_${name}`;
        request.input(parameter, type, row[index]);
        return `[${name}] = @${parameter}`;
      });
      const conditions = keyColumns.map((name) => {
        const columnIndex = table.columns.findIndex(([candidate]) => candidate === name);
        if (columnIndex < 0) throw new Error(`${table.name} missing repair key ${name}`);
        const parameter = `key_${name}`;
        request.input(parameter, table.columns[columnIndex][1], row[columnIndex]);
        return `[${name}] = @${parameter}`;
      });
      const result = await request.query(
        `UPDATE [SalesLT].[${table.name}] SET ${assignments.join(", ")} WHERE ${conditions.join(" AND ")}`,
      );
      if (result.rowsAffected[0] !== 1) {
        throw new Error(`${table.name} repair changed ${result.rowsAffected[0]} rows for ${keyColumns.join("/")}`);
      }
    }
  }
}

async function applyAndVerifyDemo(transaction, options, expected) {
  const defaultDemoScript = path.resolve(__dirname, "..", "templates", "demo_jp.sql");
  await applySqlFile(transaction, options["demo-script"] ? path.resolve(options["demo-script"]) : defaultDemoScript);
  const demoResult = await transaction.request().query("SELECT * FROM [demo_jp].[Reconciliation]");
  const reconciliation = demoResult.recordset[0];
  assertDemoReconciliation(reconciliation, expected);
  let gold = null;
  if (options.applyDemoGold) {
    const goldScript = path.resolve(__dirname, "..", "templates", "demo_jp_gold.sql");
    await applySqlFile(transaction, goldScript);
    const goldResult = await transaction.request().query("SELECT * FROM [erp_gold].[Reconciliation]");
    gold = goldResult.recordset[0];
    assertGoldReconciliation(gold, expected);
  }
  return { demoJp: reconciliation, erpGold: gold };
}

async function main() {
  const options = parseArgs(process.argv.slice(2));
  const sourceDir = options["source-dir"] ? path.resolve(options["source-dir"]) : null;
  const server = required(process.env.FABRIC_SQL_SERVER, "FABRIC_SQL_SERVER");
  const database = required(process.env.FABRIC_SQL_DATABASE, "FABRIC_SQL_DATABASE");
  const token = required(process.env.FABRIC_SQL_ACCESS_TOKEN, "FABRIC_SQL_ACCESS_TOKEN");
  if (!options.demoOnly && !options.repairSourceText && !sourceDir) {
    throw new Error("--source-dir is required unless --demo-only is used");
  }
  const tables = options.demoOnly && !options.repairSourceText ? [] : prepareTables(required(sourceDir, "--source-dir"));

  const pool = await sql.connect({
    server,
    database,
    options: { encrypt: true, trustServerCertificate: false, connectTimeout: 30000 },
    authentication: { type: "azure-active-directory-access-token", options: { token } },
  });

  try {
    if (options.repairSourceText) {
      const expected = sourceExpectations(tables);
      const result = await withTransaction(pool, async (transaction) => {
        await verifyDatabaseSource(transaction, expected);
        await repairSourceText(transaction, tables);
        await verifyDatabaseSource(transaction, expected);
        const demo = await applyAndVerifyDemo(transaction, { ...options, applyDemoGold: true }, expected);
        return demo;
      });
      console.log(JSON.stringify({
        status: "verified",
        repairedTables: tables.map((table) => table.name),
        ...result,
      }, null, 2));
      return;
    }
    if (options.demoOnly) {
      const result = await withTransaction(pool, async (transaction) => {
        const actual = await readDatabaseSource(transaction);
        return applyAndVerifyDemo(transaction, options, actual.values);
      });
      console.log(JSON.stringify({ status: "verified", ...result }, null, 2));
      return;
    }
    const expected = sourceExpectations(tables);
    const result = await withTransaction(pool, async (transaction) => {
      await assertNewSalesSchema(transaction);
      for (const table of tables) {
        await transaction.request().batch(table.ddl);
        await insertRows(transaction, table);
      }
      const actual = await verifyDatabaseSource(transaction, expected);
      let demo = { demoJp: null, erpGold: null };
      if (options.applyDemoJp) {
        demo = await applyAndVerifyDemo(transaction, options, expected);
      }
      return {
        sourceTables: Object.fromEntries(tables.map((table) => [table.name, table.rows.length])),
        databaseCounts: actual.record,
        ...demo,
      };
    });
    console.log(JSON.stringify({ status: "verified", ...result }, null, 2));
  } finally {
    await pool.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
