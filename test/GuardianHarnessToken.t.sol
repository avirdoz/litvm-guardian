// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {GuardianHarnessToken} from "../src/GuardianHarnessToken.sol";

/// Minimal inline Foundry cheatcode interface. No forge-std, no imports.
interface Vm {
    struct Log {
        bytes32[] topics;
        bytes data;
        address emitter;
    }

    function prank(address) external;
    function expectRevert() external;
    function recordLogs() external;
    function getRecordedLogs() external returns (Log[] memory);
    function readFile(string calldata) external view returns (string memory);
    function deal(address, uint256) external;
}

contract GuardianHarnessTokenTest {
    Vm private constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    bytes32 private constant TRANSFER_TOPIC =
        keccak256("Transfer(address,address,uint256)");

    GuardianHarnessToken private token;

    address private constant ALICE = address(0xA11CE);
    address private constant BOB = address(0xB0B);
    address private constant CAROL = address(0xCA401);

    function setUp() public {
        token = new GuardianHarnessToken();
    }

    // ---------------------------------------------------------------- helpers

    function _assertTrue(bool ok, string memory what) internal pure {
        require(ok, what);
    }

    function _assertEqUint(uint256 a, uint256 b, string memory what) internal pure {
        require(a == b, what);
    }

    function _assertEqAddress(address a, address b, string memory what) internal pure {
        require(a == b, what);
    }

    function _assertEqString(string memory a, string memory b, string memory what)
        internal
        pure
    {
        require(keccak256(bytes(a)) == keccak256(bytes(b)), what);
    }

    function _transferLogs(Vm.Log[] memory logs) internal pure returns (uint256 n) {
        for (uint256 i = 0; i < logs.length; i++) {
            if (logs[i].topics.length == 3 && logs[i].topics[0] == TRANSFER_TOPIC) {
                n++;
            }
        }
    }

    function _contains(string memory haystack, string memory needle)
        internal
        pure
        returns (bool)
    {
        bytes memory h = bytes(haystack);
        bytes memory n = bytes(needle);
        if (n.length == 0) return true;
        if (n.length > h.length) return false;
        for (uint256 i = 0; i <= h.length - n.length; i++) {
            bool match_ = true;
            for (uint256 j = 0; j < n.length; j++) {
                if (h[i + j] != n[j]) {
                    match_ = false;
                    break;
                }
            }
            if (match_) return true;
        }
        return false;
    }

    function _abiJson() internal view returns (string memory) {
        return vm.readFile("out/GuardianHarnessToken.sol/GuardianHarnessToken.json");
    }

    // ---------------------------------------------------- 7.1 invariant rows

    function test_I1_mint_then_burn_reconciles() public {
        vm.recordLogs();
        token.mint(address(this), 1000);
        token.burn(address(this), 400);
        Vm.Log[] memory logs = vm.getRecordedLogs();

        _assertEqUint(token.totalSupply(), 600, "supply after mint/burn");
        _assertEqUint(_transferLogs(logs), 2, "two Transfer events");
        _assertEqUint(abi.decode(logs[0].data, (uint256)), 1000, "mint amount");
        _assertEqUint(abi.decode(logs[1].data, (uint256)), 400, "burn amount");
    }

    function test_I2_unlogged_increase_no_event() public {
        token.mint(address(this), 1000);

        vm.recordLogs();
        token.setUnloggedSupply(1200);
        Vm.Log[] memory logs = vm.getRecordedLogs();

        _assertEqUint(token.totalSupply(), 1200, "supply raised");
        _assertEqUint(token.balanceOf(address(this)), 1000, "balance untouched");
        _assertEqUint(logs.length, 0, "hook emits nothing");
    }

    function test_I2_unlogged_decrease_no_event() public {
        token.mint(address(this), 1000);

        vm.recordLogs();
        token.setUnloggedSupply(700);
        Vm.Log[] memory logs = vm.getRecordedLogs();

        _assertEqUint(token.totalSupply(), 700, "supply lowered");
        _assertEqUint(token.balanceOf(address(this)), 1000, "balance untouched");
        _assertEqUint(logs.length, 0, "hook emits nothing");
    }

    function test_I3_restore_resolves() public {
        token.mint(address(this), 1000);
        token.setUnloggedSupply(700);

        vm.recordLogs();
        token.setUnloggedSupply(1000);
        Vm.Log[] memory logs = vm.getRecordedLogs();

        _assertEqUint(token.totalSupply(), 1000, "supply restored");
        _assertEqUint(logs.length, 0, "restore emits nothing");
    }

    function test_transfer_does_not_change_supply() public {
        token.mint(address(this), 500);

        vm.recordLogs();
        bool ok = token.transfer(ALICE, 200);
        Vm.Log[] memory logs = vm.getRecordedLogs();

        _assertTrue(ok, "transfer returns true");
        _assertEqUint(token.totalSupply(), 500, "supply unchanged");
        _assertEqUint(_transferLogs(logs), 1, "one Transfer event");
        _assertEqUint(token.balanceOf(address(this)), 300, "sender balance");
        _assertEqUint(token.balanceOf(ALICE), 200, "recipient balance");
    }

    // --------------------------------------------------- 7.2 hook domain

    function test_hook_accepts_zero() public {
        token.mint(address(this), 1000);
        token.setUnloggedSupply(0);
        _assertEqUint(token.totalSupply(), 0, "supply zeroed");
        _assertEqUint(token.balanceOf(address(this)), 1000, "balance untouched");
    }

    function test_hook_accepts_below_balance_sum() public {
        token.mint(address(this), 1000);
        token.setUnloggedSupply(5);
        _assertEqUint(token.totalSupply(), 5, "supply below balance sum");
    }

    function test_hook_accepts_max_uint256() public {
        token.mint(address(this), 1000);
        token.setUnloggedSupply(type(uint256).max);
        _assertEqUint(token.totalSupply(), type(uint256).max, "max accepted");
    }

    function test_hook_noop_same_value() public {
        token.mint(address(this), 1000);

        vm.recordLogs();
        token.setUnloggedSupply(1000);
        Vm.Log[] memory logs = vm.getRecordedLogs();

        _assertEqUint(token.totalSupply(), 1000, "supply unchanged");
        _assertEqUint(logs.length, 0, "no event on no-op");
    }

    function test_hook_not_additive() public {
        token.mint(address(this), 1000);
        token.setUnloggedSupply(1100);
        token.setUnloggedSupply(1050);
        _assertEqUint(token.totalSupply(), 1050, "last call wins");
    }

    function test_hook_never_touches_balance() public {
        token.mint(ALICE, 600);
        token.mint(BOB, 400);
        uint256 aliceBefore = token.balanceOf(ALICE);
        uint256 bobBefore = token.balanceOf(BOB);

        token.setUnloggedSupply(123456);

        _assertEqUint(token.balanceOf(ALICE), aliceBefore, "alice unchanged");
        _assertEqUint(token.balanceOf(BOB), bobBefore, "bob unchanged");
    }

    // ------------------------------------------- 7.3 access control/reverts

    function test_mint_non_controller_reverts() public {
        vm.prank(ALICE);
        vm.expectRevert();
        token.mint(ALICE, 1);
    }

    function test_burn_non_controller_reverts() public {
        token.mint(address(this), 100);
        vm.prank(ALICE);
        vm.expectRevert();
        token.burn(address(this), 1);
    }

    function test_hook_non_controller_reverts() public {
        vm.prank(ALICE);
        vm.expectRevert();
        token.setUnloggedSupply(1);
    }

    function test_mint_to_zero_reverts() public {
        vm.expectRevert();
        token.mint(address(0), 1);
    }

    function test_transfer_to_zero_reverts() public {
        token.mint(address(this), 10);
        vm.expectRevert();
        token.transfer(address(0), 1);
    }

    function test_burn_insufficient_reverts() public {
        token.mint(address(this), 100);
        vm.expectRevert();
        token.burn(address(this), 101);
        _assertEqUint(token.totalSupply(), 100, "supply unchanged");
    }

    function test_transfer_insufficient_reverts() public {
        token.mint(address(this), 100);
        vm.expectRevert();
        token.transfer(ALICE, 101);
    }

    function test_controller_immutable_no_setter() public view {
        _assertEqAddress(token.controller(), address(this), "controller is deployer");
        _assertTrue(!_contains(_abiJson(), "setController"), "no setController in ABI");
    }

    // ------------------------------------- 7.4 construction and metadata

    function test_constructor_zero_supply() public view {
        _assertEqUint(token.totalSupply(), 0, "zero supply");
        _assertEqUint(token.balanceOf(address(this)), 0, "zero deployer balance");
    }

    function test_controller_is_deployer() public view {
        _assertEqAddress(token.controller(), address(this), "controller == deployer");
    }

    function test_metadata_exact() public view {
        _assertEqString(token.name(), "LitVM Guardian Harness Token", "name");
        _assertEqString(token.symbol(), "gHRN", "symbol");
        _assertEqUint(uint256(token.decimals()), 18, "decimals");
    }

    function test_no_payable_path() public {
        vm.deal(address(this), 1 ether);
        (bool ok, ) = address(token).call{value: 1}("");
        _assertTrue(!ok, "value send reverts");
    }

    function test_abi_absent_members() public view {
        string memory abiJson = _abiJson();
        _assertTrue(!_contains(abiJson, "approve"), "no approve");
        _assertTrue(!_contains(abiJson, "allowance"), "no allowance");
        _assertTrue(!_contains(abiJson, "transferFrom"), "no transferFrom");
        _assertTrue(!_contains(abiJson, "receive"), "no receive");
        _assertTrue(!_contains(abiJson, "fallback"), "no fallback");
        _assertTrue(!_contains(abiJson, "upgradeTo"), "no upgradeTo");
        _assertTrue(!_contains(abiJson, "pause"), "no pause");
    }
}
